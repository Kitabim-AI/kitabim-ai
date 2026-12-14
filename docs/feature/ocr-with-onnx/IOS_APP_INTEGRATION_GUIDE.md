# Kitabim.AI — iOS App Integration Guide

**Branch:** `feature/ocr-with-onnx`  
**Audience:** iOS Engineers integrating with the Kitabim.AI Backend API  
**Related Server Spec:** [MULTI_CLIENT_API_PROTECTION_DESIGN.md](./MULTI_CLIENT_API_PROTECTION_DESIGN.md)

---

## 1. Overview & Prerequisites

The Kitabim.AI iOS app communicates directly with the FastAPI backend over HTTPS. All requests are protected by **self-hosted Apple App Attest (`DCAppAttestService`)**—zero static API secrets are embedded in the `.ipa` binary.

### 1.1 Environments

| Environment | API Base URL | Notes |
| :--- | :--- | :--- |
| **Production** | `https://kitabim.ai/api` | Requires real device App Attest (`IOS_ALLOW_SANDBOX_ATTEST=true` while on TestFlight/Xcode) |
| **Local Dev (Docker)** | `http://localhost:30800/api` | Supports Xcode Simulator via `X-Kitabim-Debug-Token` when `ENVIRONMENT=development` |

### 1.2 Xcode Project Capabilities & Backend `.env` Handshake

Enable the following capabilities on your Xcode App Target:
1. **App Attest** (`com.apple.developer.devicecheck.appattest-environment`)
2. **Sign in with Apple**
3. **Associated Domains** *(optional, for Universal Links)*: `applinks:kitabim.ai`

Share these three values with the backend maintainer to set in `.env` / `deploy/gcp/.env`:
```env
APPLE_TEAM_ID=<10-char Apple Developer Team ID>
IOS_BUNDLE_ID=ai.kitabim.app
IOS_GOOGLE_CLIENT_ID=<iOS OAuth 2.0 Client ID from Google Cloud Console>
IOS_ALLOW_SANDBOX_ATTEST=true   # Allows Xcode debug & TestFlight builds to attest
IOS_ATTEST_DEBUG_TOKEN=<dev-only secret for Xcode Simulator in local dev>
```

### 1.3 Standard Request Headers

| Header | Required? | Description |
| :--- | :--- | :--- |
| `X-Kitabim-Client-Token` | **Yes** *(physical device)* | 30-minute JWT minted by `/api/attest/ios/register` or `/api/attest/ios/assert` |
| `X-Kitabim-Debug-Token` | *Simulator only* | Matches `IOS_ATTEST_DEBUG_TOKEN` when `ENVIRONMENT != production` |
| `Authorization` | *Signed-in routes* | `Bearer <access_token>` (60-minute JWT) |
| `Accept-Language` | Recommended | `ug` (default, Uyghur error messages) or `en` |
| `X-Request-ID` | Optional | UUID string echoed back in response headers for server log correlation |

### 1.4 JSON Casing Convention (`camelCase` vs. `snake_case`)

> [!IMPORTANT]
> Different backend routers use different JSON key conventions. Do **not** set a single global `.convertFromSnakeCase` strategy across all models—use explicit `CodingKeys` or two `JSONDecoder` instances (`camelDecoder` and `snakeDecoder`):
>
> - **`camelCase` routers:** `/api/config`, `/api/attest/*`, `/api/books/*`, `/api/bookmarks/*`, `/api/chat/*` (SSE & conversations), `/api/tts/*`, `/api/questions/*`
> - **`snake_case` routers:** `/api/auth/*` (`access_token`, `refresh_token`, `display_name`, `avatar_url`), `/api/dictionary/*`, `/api/synonyms/*`, `/api/history-dictionary/*`, `/api/names-dictionary/*`, `/api/english-uyghur-dictionary/*`, `/api/proverbs/*`, `/api/quran/*`

---

## 2. Client Attestation (`DCAppAttestService`)

### 2.1 How Attestation Works

```mermaid
sequenceDiagram
    participant App as iOS App (Secure Enclave)
    participant Apple as Apple App Attest CA
    participant API as Kitabim API (/api/attest/*)

    alt First Launch (No keyId in Keychain)
        App->>App: keyId = DCAppAttestService.shared.generateKey()
        App->>API: GET /api/attest/challenge
        API-->>App: { "challenge": "<nonce>", "expiresIn": 120 }
        App->>Apple: attestKey(keyId, clientDataHash: SHA256(challenge))
        Apple-->>App: attestationObject (Data)
        App->>API: POST /api/attest/ios/register { keyId, challenge, attestationObject (base64) }
        API-->>App: { "clientToken": "<JWT>", "expiresIn": 1800 }
    else Token Renewal (Every ~28 min, no Apple call)
        App->>API: GET /api/attest/challenge
        API-->>App: { "challenge": "<nonce>", "expiresIn": 120 }
        App->>App: clientData = {"challenge":"<nonce>"} (compact UTF-8 JSON)
        App->>App: assertion = generateAssertion(keyId, clientDataHash: SHA256(clientData))
        App->>API: POST /api/attest/ios/assert { keyId, challenge, assertion (base64) }
        API-->>App: { "clientToken": "<JWT>", "expiresIn": 1800 }
    end
```

### 2.2 Drop-In Swift `AppAttestManager`

```swift
import CryptoKit
import DeviceCheck
import Foundation

struct AttestChallengeResponse: Decodable {
    let challenge: String
    let expiresIn: Int
}

struct AttestTokenResponse: Decodable {
    let clientToken: String
    let expiresIn: Int
}

actor AppAttestManager {
    private let baseURL: URL
    private let keychain: KeychainStore
    private let debugSimulatorToken: String?

    private var cachedToken: String?
    private var tokenExpiry: Date = .distantPast
    private var inFlightTask: Task<String?, Error>?

    private let keyIdStorageKey = "kitabim.attest.keyId"
    private let registeredStorageKey = "kitabim.attest.isRegistered"

    init(baseURL: URL, keychain: KeychainStore, debugSimulatorToken: String? = nil) {
        self.baseURL = baseURL
        self.keychain = keychain
        self.debugSimulatorToken = debugSimulatorToken
    }

    /// Returns headers required to pass Kitabim's `verify_client` middleware.
    func clientSecurityHeaders() async throws -> [String: String] {
        #if targetEnvironment(simulator)
        if let debugSimulatorToken, !debugSimulatorToken.isEmpty {
            return ["X-Kitabim-Debug-Token": debugSimulatorToken]
        }
        #endif

        guard let token = try await validClientToken() else {
            return [:]
        }
        return ["X-Kitabim-Client-Token": token]
    }

    private func validClientToken() async throws -> String? {
        if let cachedToken, Date().addingTimeInterval(120) < tokenExpiry {
            return cachedToken
        }
        if let existing = inFlightTask {
            return try await existing.value
        }

        let task = Task<String?, Error> {
            defer { inFlightTask = nil }
            let service = DCAppAttestService.shared
            guard service.isSupported else { return nil }

            if let keyId = keychain.readString(keyIdStorageKey),
               keychain.readString(registeredStorageKey) == "1" {
                do {
                    return try await assertExistingKey(keyId: keyId, service: service)
                } catch {
                    // If server wiped or revoked the key, clear and re-register once
                    keychain.delete(keyIdStorageKey)
                    keychain.delete(registeredStorageKey)
                }
            }
            return try await registerNewKey(service: service)
        }

        inFlightTask = task
        return try await task.value
    }

    private func fetchChallenge() async throws -> String {
        let url = baseURL.appendingPathComponent("attest/challenge")
        let (data, resp) = try await URLSession.shared.data(from: url)
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        return try JSONDecoder().decode(AttestChallengeResponse.self, from: data).challenge
    }

    private func registerNewKey(service: DCAppAttestService) async throws -> String {
        let keyId = try await service.generateKey()
        let challenge = try await fetchChallenge()
        let challengeHash = Data(SHA256.hash(data: Data(challenge.utf8)))
        let attestationObject = try await service.attestKey(keyId, clientDataHash: challengeHash)

        var req = URLRequest(url: baseURL.appendingPathComponent("attest/ios/register"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: [
            "keyId": keyId,
            "challenge": challenge,
            "attestationObject": attestationObject.base64EncodedString()
        ])

        let (data, resp) = try await URLSession.shared.data(for: req)
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            throw URLError(.userAuthenticationRequired)
        }
        let decoded = try JSONDecoder().decode(AttestTokenResponse.self, from: data)
        keychain.saveString(keyId, for: keyIdStorageKey)
        keychain.saveString("1", for: registeredStorageKey)
        cachedToken = decoded.clientToken
        tokenExpiry = Date().addingTimeInterval(TimeInterval(decoded.expiresIn))
        return decoded.clientToken
    }

    private func assertExistingKey(keyId: String, service: DCAppAttestService) async throws -> String {
        let challenge = try await fetchChallenge()
        // Server expects compact JSON: {"challenge":"<nonce>"}
        let clientDataBytes = Data(#"{"challenge":"\#(challenge)"}"#.utf8)
        let clientDataHash = Data(SHA256.hash(data: clientDataBytes))
        let assertion = try await service.generateAssertion(keyId, clientDataHash: clientDataHash)

        var req = URLRequest(url: baseURL.appendingPathComponent("attest/ios/assert"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: [
            "keyId": keyId,
            "challenge": challenge,
            "assertion": assertion.base64EncodedString(),
            "clientData": clientDataBytes.base64EncodedString()
        ])

        let (data, resp) = try await URLSession.shared.data(for: req)
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            throw URLError(.userAuthenticationRequired)
        }
        let decoded = try JSONDecoder().decode(AttestTokenResponse.self, from: data)
        cachedToken = decoded.clientToken
        tokenExpiry = Date().addingTimeInterval(TimeInterval(decoded.expiresIn))
        return decoded.clientToken
    }
}
```

---

## 3. Guest Browsing, Native Sign-In & Session Refresh

### 3.1 Guest vs. Signed-In Access Matrix

| Capability | Guest (No Bearer JWT) | Signed-In (`reader` / `editor` / `admin`) |
| :--- | :--- | :--- |
| Library Showcase, Search, Categories, Cover Images | Allowed | Allowed |
| Book Pages `1 .. 20` | Allowed | Allowed |
| Book Pages `21+` | **`403 Forbidden`** *(show Sign-In sheet)* | Allowed |
| Featured Homepage Questions & Cached Answers | Allowed | Allowed |
| Dictionaries, Synonyms, History, Names, Proverbs, Quran | Allowed | Allowed |
| Reading Progress ("Continue Reading") & Bookmarks | **`401 Unauthorized`** | Allowed |
| Live AI Chat (`POST /api/chat/stream`) & Conversations | **`401 Unauthorized`** | Allowed *(daily role limit)* |
| Question-Answer TTS (`POST /api/tts/answer`) | **`401 Unauthorized`** | Allowed *(cached replays free; uncached daily limit)* |

### 3.2 Authentication Endpoints (`/api/auth/*` — `snake_case`)

| Method & Path | Request Body | Response (`200 OK`) |
| :--- | :--- | :--- |
| `POST /api/auth/apple/token` | `{ "identityToken": "<JWT>", "displayName": "Optional Full Name" }` | `{ "access_token": "...", "refresh_token": "...", "token_type": "bearer" }` |
| `POST /api/auth/google/token` | `{ "idToken": "<Google iOS SDK idToken>" }` | `{ "access_token": "...", "refresh_token": "...", "token_type": "bearer" }` |
| `POST /api/auth/refresh` | `{ "refresh_token": "<stored refresh JWT>" }` | `{ "access_token": "...", "token_type": "bearer" }` *(refresh token is non-rotating, 7-day TTL)* |
| `GET /api/auth/me` | — *(requires `Authorization: Bearer`)* | `UserProfile` (`id`, `email`, `display_name`, `avatar_url`, `role`, `provider`, `is_active`) |
| `POST /api/auth/logout` | `{ "refresh_token": "<stored refresh JWT>" }` | `{ "message": "..." }` *(revokes refresh token in DB)* |

> [!NOTE]
> **Apple First-Login Name Rule:** Apple's `ASAuthorizationAppleIDCredential.fullName` is only populated on the **very first** authorization. Format it via `PersonNameComponentsFormatter` and pass it as `"displayName"` to `POST /api/auth/apple/token` (and cache it locally until the token exchange succeeds).

### 3.3 Drop-In Keychain & Authenticated API Client (`KitabimAPIClient`)

```swift
import Foundation
import Security

final class KeychainStore: @unchecked Sendable {
    private let service = "ai.kitabim.app.auth"

    func saveString(_ value: String, for account: String) {
        let data = Data(value.utf8)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
        var attrs = query
        attrs[kSecValueData as String] = data
        attrs[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(attrs as CFDictionary, nil)
    }

    func readString(_ account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var result: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    func delete(_ account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
    }
}

struct AuthTokensResponse: Decodable {
    let access_token: String
    let refresh_token: String?
    let token_type: String
}

struct UserProfile: Decodable, Sendable {
    let id: String
    let email: String
    let display_name: String
    let avatar_url: String?
    let role: String        // "admin" | "editor" | "reader"
    let provider: String?   // "apple" | "google" | "facebook" | ...
}

enum KitabimAPIError: Error {
    case unauthorized
    case guestPageLimitReached
    case quotaExceeded(String)
    case httpError(Int, String)
}

actor KitabimAPIClient {
    let baseURL: URL
    private let keychain: KeychainStore
    private let attestManager: AppAttestManager
    private var language: String = "ug"
    private var refreshTask: Task<String?, Never>?

    private let accessKey = "kitabim.jwt.access"
    private let refreshKey = "kitabim.jwt.refresh"

    init(baseURL: URL, keychain: KeychainStore, attestManager: AppAttestManager) {
        self.baseURL = baseURL
        self.keychain = keychain
        self.attestManager = attestManager
    }

    func setLanguage(_ lang: String) {
        self.language = (lang == "en") ? "en" : "ug"
    }

    func saveTokens(access: String, refresh: String?) {
        keychain.saveString(access, for: accessKey)
        if let refresh { keychain.saveString(refresh, for: refreshKey) }
    }

    func clearTokens() {
        keychain.delete(accessKey)
        keychain.delete(refreshKey)
    }

    /// Builds an authenticated & attested URLRequest for JSON or streaming endpoints.
    func authorizedRequest(
        path: String,
        method: String = "GET",
        queryItems: [URLQueryItem] = [],
        jsonBody: Encodable? = nil
    ) async throws -> URLRequest {
        var components = URLComponents(url: baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !queryItems.isEmpty { components.queryItems = queryItems }

        var req = URLRequest(url: components.url!)
        req.httpMethod = method
        req.setValue(language, forHTTPHeaderField: "Accept-Language")
        req.setValue(UUID().uuidString, forHTTPHeaderField: "X-Request-ID")

        let secHeaders = try await attestManager.clientSecurityHeaders()
        for (k, v) in secHeaders { req.setValue(v, forHTTPHeaderField: k) }

        if let access = keychain.readString(accessKey) {
            req.setValue("Bearer \(access)", forHTTPHeaderField: "Authorization")
        }
        if let jsonBody {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONEncoder().encode(jsonBody)
        }
        return req
    }

    /// Executes a request with automatic single-flight 401 token refresh & retry.
    func send(_ path: String, method: String = "GET", queryItems: [URLQueryItem] = [], jsonBody: Encodable? = nil) async throws -> (Data, HTTPURLResponse) {
        let initialReq = try await authorizedRequest(path: path, method: method, queryItems: queryItems, jsonBody: jsonBody)
        let (data, resp) = try await URLSession.shared.data(for: initialReq)
        guard let http = resp as? HTTPURLResponse else { throw URLError(.badServerResponse) }

        if http.statusCode == 401, keychain.readString(refreshKey) != nil {
            if let newAccess = await refreshAccessToken() {
                var retryReq = initialReq
                retryReq.setValue("Bearer \(newAccess)", forHTTPHeaderField: "Authorization")
                let (rData, rResp) = try await URLSession.shared.data(for: retryReq)
                guard let rHttp = rResp as? HTTPURLResponse else { throw URLError(.badServerResponse) }
                try throwIfError(status: rHttp.statusCode, data: rData)
                return (rData, rHttp)
            }
            clearTokens()
            throw KitabimAPIError.unauthorized
        }

        try throwIfError(status: http.statusCode, data: data)
        return (data, http)
    }

    private func refreshAccessToken() async -> String? {
        if let refreshTask { return await refreshTask.value }
        let task = Task<String?, Never> {
            defer { refreshTask = nil }
            guard let refresh = keychain.readString(refreshKey) else { return nil }
            var req = URLRequest(url: baseURL.appendingPathComponent("auth/refresh"))
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: ["refresh_token": refresh])
            guard let (data, resp) = try? await URLSession.shared.data(for: req),
                  (resp as? HTTPURLResponse)?.statusCode == 200,
                  let decoded = try? JSONDecoder().decode(AuthTokensResponse.self, from: data) else {
                return nil
            }
            keychain.saveString(decoded.access_token, for: accessKey)
            return decoded.access_token
        }
        refreshTask = task
        return await task.value
    }

    private func throwIfError(status: Int, data: Data) throws {
        guard !(200..<300).contains(status) else { return }
        let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String ?? ""
        if status == 401 { throw KitabimAPIError.unauthorized }
        if status == 403 && detail.localizedCaseInsensitiveContains("20") {
            throw KitabimAPIError.guestPageLimitReached
        }
        if status == 429 { throw KitabimAPIError.quotaExceeded(detail) }
        throw KitabimAPIError.httpError(status, detail)
    }
}
```

---

## 4. Library Discovery, Search & Book Reader (`camelCase`)

### 4.1 Core Endpoints

| Endpoint | Query Params | Response |
| :--- | :--- | :--- |
| `GET /api/config` | — | `{ collectionPageSize: Int, showChatCost: Bool, ttsEnabled: Bool, maxUploadMb: Int }` |
| `GET /api/books/library-showcase` | — | `LibraryShowcaseResponse` (`featured`, `mostViewed`, `recentlyAdded`, `trendingInAi`, `collections`, `categoryRows`, `quickReads`, `categories`) |
| `GET /api/books/` | `page=1`, `pageSize=40` (`<=50`), `q`, `category`, `sortBy` (`uploadDate`\|`readCount`\|`title`\|`author`\|`totalPages`), `order` (`-1` desc \| `1` asc), `groupByWork` (`Bool`) | `{ books: [Book], total: Int, totalReady: Int, page: Int, pageSize: Int }` |
| `GET /api/books/suggest` | `q` | Autocomplete book title/author suggestions |
| `GET /api/books/content-search` | `q`, `page=1`, `pageSize=20` | `{ hits: [ContentSearchHit], total: Int, page: Int, pageSize: Int }` *(note: top-level `page_size` is snake_case; `ContentSearchHit` fields are `camelCase`)* |
| `GET /api/books/{book_id}` | — | `Book` metadata (`totalPages`, `contentPageOffset`, `contentPageMap`, `hasSummary`, `categories`, ...) |
| `GET /api/books/{book_id}/pages` | `skip=0`, `limit=20` (`<=200`) | `[BookPage]` *(Guests clamped to `skip < 20`, `403` at `skip >= 20`)* |
| `GET /api/books/{book_id}/pages/{page_num}` | — *(1-indexed)* | `BookPage` *(Guests get `403` for `page_num > 20`)* |
| `GET /api/books/{book_id}/summary` | — | Book-level Uyghur summary markdown (when `book.hasSummary == true`) |

### 4.2 Swift Models & Cover URL Resolution

```swift
struct Book: Decodable, Identifiable, Sendable {
    let id: String
    let title: String
    let author: String
    let volume: Int?
    let totalPages: Int
    let coverUrl: String?
    let categories: [String]
    let readCount: Int
    let hasSummary: Bool
    let contentPageOffset: Int

    /// Resolves both relative `/api/covers/{id}.jpg` paths and direct GCS HTTPS URLs.
    func resolvedCoverURL(siteOrigin: URL = URL(string: "https://kitabim.ai")!) -> URL {
        if let coverUrl, !coverUrl.isEmpty {
            if coverUrl.hasPrefix("http://") || coverUrl.hasPrefix("https://") {
                return URL(string: coverUrl)!
            }
            let relative = coverUrl.hasPrefix("/") ? String(coverUrl.dropFirst()) : coverUrl
            return siteOrigin.appendingPathComponent(relative)
        }
        return siteOrigin.appendingPathComponent("api/covers/\(id).jpg")
    }
}

struct BookPage: Decodable, Identifiable, Sendable {
    var id: Int { pageNumber }
    let pageNumber: Int             // 1-indexed PDF/physical page number
    let displayPageNumber: String?  // Printed book page label when contentPageOffset is set
    let text: String?               // Uyghur Markdown (headings `#`, footnotes, pipe-table ToCs)
    let status: String
    let isToc: Bool
}
```

### 4.3 Uyghur RTL Rendering Notes for iOS
- Apply `.environment(\.layoutDirection, .rightToLeft)` on Uyghur reader, dictionary, and chat views, and bundle a clean Uyghur Arabic font (e.g. *UKIJ Tuz*, *UKIJ Ekran*, or *Noto Naskh Arabic*) with generous line spacing (`lineSpacing(8)`).
- Pages where `isToc == true` often contain Markdown pipe tables (`| Chapter | Page |`) representing the Table of Contents.
- Always track `pageNumber` (`1 ... totalPages`) for API calls/bookmarks, while showing `displayPageNumber ?? "\(pageNumber)"` in the UI footer when available.

---

## 5. Silent Reading Progress & Bookmarks (`camelCase` Responses)

| Method & Path | Request Body (`snake_case`) | Response (`camelCase`) |
| :--- | :--- | :--- |
| `PUT /api/bookmarks/progress/{book_id}` | `{ "page_number": 42 }` | `{ "bookId": "...", "pageNumber": 42, "updatedAt": "..." }` |
| `GET /api/bookmarks/progress/{book_id}` | — | `{ "pageNumber": 42 }` *(or `null` if never read)* |
| `GET /api/bookmarks/progress?limit=50` | — | `{ "items": [{ "bookId", "bookTitle", "bookCoverUrl", "pageNumber", "updatedAt" }] }` |
| `POST /api/bookmarks/{book_id}` | `{ "page_number": 42, "name": "...", "quote_text": "..." }` | `BookmarkItem` (`id`, `bookId`, `bookTitle`, `pageNumber`, `name`, `quoteText`, `createdAt`) |
| `GET /api/bookmarks/?book_id={optional}` | — | `{ "bookmarks": [BookmarkItem] }` |
| `PATCH /api/bookmarks/{bookmark_id}` | `{ "name": "New label" }` | `BookmarkItem` |
| `DELETE /api/bookmarks/{bookmark_id}` | — | `{ "success": true }` |

*Tip:* Debounce `PUT /api/bookmarks/progress/{book_id}` by ~1.5 seconds as the user scrolls pages so rapid swiping doesn't fire a request per page.

---

## 6. AI Chat (SSE Streaming, Conversations & Citation Deep Links)

### 6.1 Validation & Sample Question Rules
1. **Uyghur Script Requirement:** `ChatRequest.question` must be `1...500` characters and **must contain at least one Uyghur/Arabic script character** (`[\u0600-\u06FF\uFB50-\uFDFF\uFE70-\uFEFF]`), otherwise FastAPI returns `422 Unprocessable Entity`.
2. **Homepage Featured Sample Questions (Guest-Friendly):**
   - `GET /api/questions/featured?limit=20` → list of curated questions (`id`, `question`, `bookId`, `bookTitle`, `isGlobal`).
   - `GET /api/questions/featured/answer?question=...&eval_id=...` → instant `$0` cached answer (`cached`, `evalId`, `question`, `answer`, `usedBookIds`, `cost`) that works **even for guests**!
   - If a signed-in user taps a sample question in chat, pass `"fromSampleQuestion": true` and `"sampleEvalId": item.id` so cached hits do not consume their daily chat limit.
3. **Multi-Turn Context:** On follow-up turns within the same conversation, pass back `"conversationId"` and `"contextBookIds"` returned in the previous `done` event.

### 6.2 Conversation & Feedback Endpoints

- `GET /api/chat/usage` → `{ "usage": Int, "limit": Int?, "hasReachedLimit": Bool }`
- `GET /api/chat/conversations?limit=50&offset=0&book_id=...&is_global=...` → `{ "conversations": [...] }`
- `GET /api/chat/conversations/{conversation_id}/messages?limit=100` → `{ "messages": [...] }`
- `DELETE /api/chat/conversations/{conversation_id}` → `{ "ok": true, "id": "..." }`
- `POST /api/chat/feedback` → body `{ "eval_id": 123, "feedback": "positive" | "negative" }`

### 6.3 SSE Streaming (`POST /api/chat/stream`) & Drop-In Swift Parser

Each SSE frame is a line starting with `data: ` followed by JSON:
- `{"chunk": "..."}` → **append** `chunk` to the live assistant message buffer.
- `{"correction": "..."}` → **replace** the entire assistant message buffer with `correction` (emitted at the end of synthesis when the backend normalizes malformed citation links).
- `{"done": true, "cached": false, "conversationId": "...", "contextBookIds": [...], "evalId": 456, "messageId": "...", "usage": {...}, "cost": {...}}` → stream finished; store `evalId` and `messageId` for TTS playback and thumbs feedback.
- `{"error": "..."}` → display localized error message.

```swift
import Foundation

struct ChatStreamRequest: Encodable {
    let question: String
    var bookId: String? = nil          // nil or "global" when isGlobal == true
    var isGlobal: Bool = true
    var conversationId: String? = nil
    var currentPage: Int? = nil
    var contextBookIds: [String] = []
    var exactPhrase: Bool = false
    var fromSampleQuestion: Bool = false
    var sampleEvalId: Int? = nil
}

enum ChatStreamEvent: Sendable {
    case chunk(String)
    case replaceFullText(String)
    case completed(conversationId: String?, evalId: Int?, messageId: String?, contextBookIds: [String])
    case error(String)
}

extension KitabimAPIClient {
    func streamChat(_ body: ChatStreamRequest) -> AsyncThrowingStream<ChatStreamEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    var req = try await authorizedRequest(path: "chat/stream", method: "POST", jsonBody: body)
                    req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                    req.timeoutInterval = 180

                    let (bytes, response) = try await URLSession.shared.bytes(for: req)
                    guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
                        throw KitabimAPIError.httpError((response as? HTTPURLResponse)?.statusCode ?? 500, "Stream failed")
                    }

                    for try await line in bytes.lines {
                        guard line.hasPrefix("data: ") else { continue }
                        let jsonStr = String(line.dropFirst(6))
                        guard let data = jsonStr.data(using: .utf8),
                              let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }

                        if let err = obj["error"] as? String {
                            continuation.yield(.error(err))
                        } else if let chunk = obj["chunk"] as? String {
                            continuation.yield(.chunk(chunk))
                        } else if let corrected = obj["correction"] as? String {
                            continuation.yield(.replaceFullText(corrected))
                        } else if obj["done"] as? Bool == true {
                            continuation.yield(.completed(
                                conversationId: obj["conversationId"] as? String,
                                evalId: obj["evalId"] as? Int,
                                messageId: obj["messageId"] as? String,
                                contextBookIds: obj["contextBookIds"] as? [String] ?? []
                            ))
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
```

### 6.4 Handling Citation Links (`ref:book_id:page1,page2`) in SwiftUI

Assistant Markdown answers embed clickable book/page citations using the custom `ref:` URL scheme:
```markdown
[تارىخى رەشىدىي، 14-بەت](ref:8f1c2a9b:14,15)
```
Intercept `ref:` links in SwiftUI with `.environment(\.openURL, ...)`:
```swift
.environment(\.openURL, OpenURLAction { url in
    guard url.scheme == "ref" else { return .systemAction }
    // Format: ref:<book_id>:<page1>,<page2>
    let raw = url.absoluteString.replacingOccurrences(of: "ref:", with: "")
    let parts = raw.split(separator: ":", maxSplits: 1).map(String.init)
    if let bookId = parts.first {
        let firstPage = parts.count > 1
            ? Int(parts[1].split(separator: ",").first ?? "1") ?? 1
            : 1
        openBookReader(bookId: bookId, page: firstPage)
    }
    return .handled
})
```

---

## 7. Question-Answer TTS (`POST /api/tts/answer`)

### 7.1 Dual-Format Contract (Instant MP3 Cache Hit vs. Live PCM Stream)

Send `{ "messageId": "<conversation_message_id>" }` **or** `{ "evalId": 456 }` to `POST /api/tts/answer`:

| Case | Response Headers | `Content-Type` | iOS Playback Strategy |
| :--- | :--- | :--- | :--- |
| **Cache HIT** *(free, unlimited)* | `X-TTS-Cache: hit`<br>`X-TTS-Duration-Sec: ...` | `audio/mpeg` | Buffer `Data` and play via `AVAudioPlayer` (supports scrubbing & speed control). |
| **Cache MISS** *(streams in ~1–2s)* | `X-TTS-Cache: miss`<br>`X-TTS-Sample-Rate: 24000` | `audio/pcm; rate=24000; channels=1; encoding=s16le` | Stream chunks via `URLSession.bytes(for:)`, convert `Int16` LE → `Float32`, and schedule onto `AVAudioEngine` + `AVAudioPlayerNode`. |

Check user quota with `GET /api/tts/usage` → `{ "usage": Int, "limit": Int?, "hasReachedLimit": Bool }`.

### 7.2 Drop-In Swift Dual-Mode TTS Player (`AVAudioPlayer` + `AVAudioEngine`)

```swift
import AVFoundation
import Foundation

@MainActor
final class AnswerTtsPlayer: ObservableObject {
    @Published private(set) var isPlaying = false

    private var mp3Player: AVAudioPlayer?
    private var engine: AVAudioEngine?
    private var playerNode: AVAudioPlayerNode?
    private var streamTask: Task<Void, Never>?

    func stop() {
        streamTask?.cancel()
        streamTask = nil
        mp3Player?.stop()
        mp3Player = nil
        playerNode?.stop()
        engine?.stop()
        playerNode = nil
        engine = nil
        isPlaying = false
    }

    func playAnswer(client: KitabimAPIClient, messageId: String? = nil, evalId: Int? = nil) {
        stop()
        isPlaying = true

        streamTask = Task {
            do {
                try AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
                try AVAudioSession.sharedInstance().setActive(true)

                struct TtsBody: Encodable {
                    let messageId: String?
                    let evalId: Int?
                }
                let req = try await client.authorizedRequest(
                    path: "tts/answer",
                    method: "POST",
                    jsonBody: TtsBody(messageId: messageId, evalId: evalId)
                )
                let (bytes, resp) = try await URLSession.shared.bytes(for: req)
                guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
                    stop()
                    return
                }

                let cacheStatus = http.value(forHTTPHeaderField: "X-TTS-Cache") ?? ""
                let mime = (http.mimeType ?? "").lowercased()

                if cacheStatus == "hit" || mime.contains("mpeg") {
                    var mp3Data = Data()
                    for try await byte in bytes { mp3Data.append(byte) }
                    let player = try AVAudioPlayer(data: mp3Data)
                    self.mp3Player = player
                    player.play()
                } else {
                    let sampleRate = Double(http.value(forHTTPHeaderField: "X-TTS-Sample-Rate") ?? "24000") ?? 24000
                    try await playLivePCMStream(bytes: bytes, sampleRate: sampleRate)
                }
            } catch {
                if !Task.isCancelled { stop() }
            }
        }
    }

    private func playLivePCMStream(bytes: URLSession.AsyncBytes, sampleRate: Double) async throws {
        let engine = AVAudioEngine()
        let node = AVAudioPlayerNode()
        let format = AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: 1)!
        engine.attach(node)
        engine.connect(node, to: engine.mainMixerNode, format: format)
        try engine.start()
        node.play()
        self.engine = engine
        self.playerNode = node

        // Accumulate ~100ms chunks (4800 bytes @ 24kHz 16-bit mono), preserving odd byte boundaries
        let targetChunkBytes = 4800
        var buffer = Data()

        for try await byte in bytes {
            if Task.isCancelled { break }
            buffer.append(byte)
            if buffer.count >= targetChunkBytes {
                let evenCount = buffer.count & ~1
                scheduleInt16Chunk(buffer.prefix(evenCount), format: format, on: node)
                buffer.removeFirst(evenCount)
            }
        }
        if buffer.count >= 2 && !Task.isCancelled {
            let evenCount = buffer.count & ~1
            scheduleInt16Chunk(buffer.prefix(evenCount), format: format, on: node)
        }
    }

    private func scheduleInt16Chunk(_ pcmBytes: Data, format: AVAudioFormat, on node: AVAudioPlayerNode) {
        let frameCount = AVAudioFrameCount(pcmBytes.count / 2)
        guard frameCount > 0,
              let pcmBuffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frameCount),
              let channel = pcmBuffer.floatChannelData?[0] else { return }
        pcmBuffer.frameLength = frameCount

        pcmBytes.withUnsafeBytes { raw in
            guard let base = raw.baseAddress?.assumingMemoryBound(to: Int16.self) else { return }
            for i in 0..<Int(frameCount) {
                let sample = Int16(littleEndian: base[i])
                channel[i] = Float(sample) / 32768.0
            }
        }
        node.scheduleBuffer(pcmBuffer, completionHandler: nil)
    }
}
```

---

## 8. Reference Corpora (Dictionaries, Proverbs & Quran — `snake_case`)

All 7 reference corpora are **publicly readable** (guests + signed-in users):

| Corpus | Endpoints | Entry JSON Shape (`snake_case`) |
| :--- | :--- | :--- |
| **Uyghur Definition Dictionary** | `GET /api/dictionary?skip=0&limit=20&letter_group=...`<br>`GET /api/dictionary/search?q=...&limit=10`<br>`GET /api/dictionary/letter-groups`<br>`GET /api/dictionary/stats?letter_group=...`<br>`GET /api/dictionary/check-spelling?word=...` | `{ id: Int, word: String, definition: String?, audio: String? }`<br>Spell check: `{ is_known: Bool, word: String?, suggestions: [{ id, word, score }] }` |
| **Uyghur Synonyms** | `GET /api/synonyms?skip=0&limit=20&letter_group=...`<br>`GET /api/synonyms/search?q=...&limit=10`<br>`GET /api/synonyms/lookup?word=...`<br>`GET /api/synonyms/letter-groups` · `/stats` | `{ id: Int, word: String, letter_group: String, synonyms: [String] }` |
| **History Dictionary** | `GET /api/history-dictionary?skip=0&limit=20&letter_group=...`<br>`GET /api/history-dictionary/search?q=...&limit=10`<br>`GET /api/history-dictionary/letter-groups` · `/stats` | `{ id: Int, term: String, transliteration: String?, definition: String?, letter_group: String, is_ai_generated: Bool, aliases: [String] }` |
| **Uyghur Names** | `GET /api/names-dictionary?skip=0&limit=20&letter_group=...`<br>`GET /api/names-dictionary/search?q=...&limit=10`<br>`GET /api/names-dictionary/letter-groups` · `/stats` | `{ id: Int, name: String, letter_group: String }` |
| **English–Uyghur Dictionary** | `GET /api/english-uyghur-dictionary?skip=0&limit=20&letter_group=...`<br>`GET /api/english-uyghur-dictionary/search?q=...&limit=10`<br>`GET /api/english-uyghur-dictionary/letter-groups` · `/stats` | `{ id: Int, english: String, uyghur: String, letter_group: String }` |
| **Uyghur Proverbs** | `GET /api/proverbs?skip=0&limit=20&letter_group=...`<br>`GET /api/proverbs/search?q=...&limit=10`<br>`GET /api/proverbs/stats`<br>`GET /api/books/random-proverb` *(homepage daily proverb)* | `{ id: Int, text: String, volume: Int?, page_number: Int? }` |
| **Quran (Arabic / Uyghur / English)** | `GET /api/quran/surahs`<br>`GET /api/quran?skip=0&limit=50&surah=1`<br>`GET /api/quran/search?q=...&limit=15`<br>`GET /api/quran/stats?surah=...` | Surah: `{ surah: Int, surah_name_en, surah_name_ar, surah_name_ug }`<br>Ayah: `{ id: Int, surah: Int, surah_name_en, surah_name_ar, surah_name_ug, ayah: Int, text_ar, text_en, text_ug }` |

---

## 9. Share Links & Universal Links (`/api/share/*`)

When sharing a book, page, or Q&A answer via iOS `ShareLink`, always share the backend OpenGraph preview URLs so iMessage, WhatsApp, Telegram, and X render rich Uyghur title/cover cards:

- **Share Book:** `https://kitabim.ai/api/share/book/{book_id}`
- **Share Page:** `https://kitabim.ai/api/share/page/{book_id}/{page_number}`
- **Share Q&A Answer:** `https://kitabim.ai/api/share/qa?id={eval_id}`

*(When a human taps those links, [`share_router.py`](../../../services/backend/api/endpoints/share_router.py) responds with `302 Redirect` to the corresponding `https://kitabim.ai/...` deep link, which Universal Links can route directly into the iOS app once `/.well-known/apple-app-site-association` is served on `kitabim.ai`.)*
