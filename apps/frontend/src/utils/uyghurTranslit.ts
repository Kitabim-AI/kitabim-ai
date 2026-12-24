/**
 * Standard 2008 Uyghur Latin Yëziqi (ULY) transliteration engine.
 * Reference: https://en.wikipedia.org/wiki/Uyghur_Latin_alphabet (Jan 2008 revision).
 *
 * Key rules:
 * - 'ې' -> 'ë' (2008 ISO/IEC 8859-1 standard; legacy 'é' accepted on input).
 * - Word-initial hamza ('ئ' + vowel): dropped.
 * - Medial hamza ('ئ' + vowel): ASCII "'" (matches BGN/PCGN 2023 & UKIJ:
 *   'mu\'amile', 'sa\'et', 'a\'ile', 'qur\'an', 'mes\'ul').
 *   ulyToUey() still accepts adjacent vowels without "'" on input ('muamile' -> 'مۇئامىلە').
 * - Digraph disambiguation: n+g -> n'g, n+gh -> n'gh, s+h -> s'h, z+h -> z'h.
 * - Preserves diacriticized Arabic/Quranic runs, URLs, markdown syntax/ref targets,
 *   HTML tags, {{placeholders}}, [CRLF] markers, and existing Latin tokens.
 */

export interface UeyToUlyOptions {
  /** Capitalize first letter of each sentence. */
  sentenceCase?: boolean;
  /** Title-case words (for book titles, authors, categories, surah names). */
  titleCase?: boolean;
  /** Preserve diacriticized Arabic / Quranic script runs untouched (default: true). */
  preserveArabic?: boolean;
}

const UYGHUR_VOWELS = new Set(['ا', 'ە', 'ې', 'ى', 'و', 'ۇ', 'ۆ', 'ۈ']);
const ARABIC_SCRIPT_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/;
const ARABIC_DIACRITIC_RE = /[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]/;
const ARABIC_ONLY_LETTERS_RE = /[ثذصضطظع]/;

const CHAR_MAP: Record<string, string> = {
  'ا': 'a',
  'ە': 'e',
  'ب': 'b',
  'پ': 'p',
  'ت': 't',
  'ج': 'j',
  'چ': 'ch',
  'خ': 'x',
  'د': 'd',
  'ر': 'r',
  'ز': 'z',
  'ژ': 'zh',
  'س': 's',
  'ش': 'sh',
  'غ': 'gh',
  'ف': 'f',
  'ق': 'q',
  'ك': 'k',
  'گ': 'g',
  'ڭ': 'ng',
  'ل': 'l',
  'م': 'm',
  'ن': 'n',
  'ھ': 'h',
  'و': 'o',
  'ۇ': 'u',
  'ۆ': 'ö',
  'ۈ': 'ü',
  'ۋ': 'w',
  'ې': 'ë',
  'ى': 'i',
  'ي': 'y',
  // Punctuation
  '،': ',',
  '؛': ';',
  '؟': '?',
  '«': '\u201C',
  '»': '\u201D',
  '‹': '\u2018',
  '›': '\u2019',
  // Eastern Arabic-Indic digits
  '٠': '0',
  '١': '1',
  '٢': '2',
  '٣': '3',
  '٤': '4',
  '٥': '5',
  '٦': '6',
  '٧': '7',
  '٨': '8',
  '٩': '9',
  // Extended Arabic-Indic digits (Persian/Urdu OCR artifacts)
  '۰': '0',
  '۱': '1',
  '۲': '2',
  '۳': '3',
  '۴': '4',
  '۵': '5',
  '۶': '6',
  '۷': '7',
  '۸': '8',
  '۹': '9',
};

const REVERSE_SINGLE_MAP: Record<string, string> = {
  a: 'ا',
  e: 'ە',
  b: 'ب',
  p: 'پ',
  t: 'ت',
  j: 'ج',
  x: 'خ',
  d: 'د',
  r: 'ر',
  z: 'ز',
  s: 'س',
  f: 'ف',
  q: 'ق',
  k: 'ك',
  g: 'گ',
  l: 'ل',
  m: 'م',
  n: 'ن',
  h: 'ھ',
  o: 'و',
  u: 'ۇ',
  ö: 'ۆ',
  ü: 'ۈ',
  w: 'ۋ',
  ë: 'ې',
  i: 'ى',
  y: 'ي',
  // Common Latin fallbacks / aliases
  v: 'ۋ',
  c: 'چ',
};

const REVERSE_DIGRAPH_MAP: Record<string, string> = {
  ch: 'چ',
  sh: 'ش',
  gh: 'غ',
  ng: 'ڭ',
  zh: 'ژ',
};

const LATIN_VOWELS = new Set(['a', 'e', 'ë', 'i', 'o', 'ö', 'u', 'ü']);
const UYGHUR_LETTER_OR_HAMZA_RE = /[ئاەبپتجچخددرزژسشغفقكگڭلمنھوۇۆۈۋېىي]/;

/** Normalize OCR artifacts and Arabic presentation forms before transliteration. */
export function normalizeUyghurForTranslit(text: string): string {
  if (!text) return '';
  // Strip null bytes and normalize presentation forms via NFKC only for FB50-FEFF ranges
  let normalized = text.replace(/\x00/g, '').replace(/[\uFB50-\uFDFF\uFE70-\uFEFF]/g, (ch) => {
    const nf = ch.normalize('NFKC');
    return nf || ch;
  });
  return normalized
    .replace(/\u064a\u0654/g, '\u0626') // ئ -> ئ
    .replace(/ئ/g, 'ئ')
    .replace(/ة/g, 'ە')
    .replace(/ہ/g, 'ە')
    .replace(/ے/g, 'ې')
    .replace(/[\u200c\u200d\u200b\u0640]/g, ''); // ZWNJ, ZWJ, ZWSP, tatweel
}

function isUyghurChar(ch: string): boolean {
  return ch === 'ئ' || UYGHUR_VOWELS.has(ch) || (ch in CHAR_MAP && ARABIC_SCRIPT_RE.test(ch));
}

function isArabicWord(word: string): boolean {
  if (!ARABIC_SCRIPT_RE.test(word)) return false;
  return ARABIC_DIACRITIC_RE.test(word) || ARABIC_ONLY_LETTERS_RE.test(word);
}

/** Check whether a text segment looks predominantly like diacriticized Arabic (e.g. Quran). */
export function isPredominantlyArabicText(text: string): boolean {
  if (!text || !ARABIC_SCRIPT_RE.test(text)) return false;
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return false;
  const arabicWords = words.filter(isArabicWord).length;
  return arabicWords / words.length >= 0.5;
}

/** Transliterate a single Uyghur plain-text segment (no markdown/URLs/HTML). */
function transliterateSegment(segment: string, preserveArabic: boolean): string {
  if (!segment) return '';

  // Split into whitespace/token runs so Arabic/Quranic words stay intact even next to Uyghur words.
  if (preserveArabic && (ARABIC_DIACRITIC_RE.test(segment) || ARABIC_ONLY_LETTERS_RE.test(segment))) {
    const tokens = segment.split(/(\s+|[()«»""''„“”‘’.,:;!?،؛؟\[\]{}]+)/);
    return tokens
      .map((tok) => {
        if (!tok) return tok;
        if (isArabicWord(tok)) return tok;
        return transliteratePlainChars(tok);
      })
      .join('');
  }

  return transliteratePlainChars(segment);
}

function transliteratePlainChars(input: string): string {
  const chars = Array.from(input);
  const out: string[] = [];

  for (let i = 0; i < chars.length; i++) {
    const ch = chars[i];
    const prev = i > 0 ? chars[i - 1] : '';
    const next = i + 1 < chars.length ? chars[i + 1] : '';

    if (ch === 'ئ') {
      const prevIsUyghurLetter = prev !== '' && isUyghurChar(prev) && prev !== 'ئ';
      const nextIsVowel = next !== '' && UYGHUR_VOWELS.has(next);

      if (!prevIsUyghurLetter) {
        // Word-initial hamza: drop
        continue;
      }
      if (nextIsVowel) {
        // Medial hamza before vowel: emit ASCII apostrophe per BGN/PCGN 2023 & UKIJ
        out.push("'");
        continue;
      }
      // Standalone/final hamza
      continue;
    }

    const mapped = CHAR_MAP[ch];
    if (mapped !== undefined) {
      // Digraph disambiguation
      if (ch === 'ن' && (next === 'گ' || next === 'غ')) {
        out.push("n'");
        continue;
      }
      if (ch === 'س' && next === 'ھ') {
        out.push("s'");
        continue;
      }
      if (ch === 'ز' && next === 'ھ') {
        out.push("z'");
        continue;
      }
      out.push(mapped);
    } else {
      out.push(ch);
    }
  }

  return out.join('');
}

// Preserves {{placeholders}}, [CRLF], markdown/citation targets, URLs, and HTML tags
const PROTECTED_TOKEN_RE =
  /(\{\{[^}]+\}\}|\[CRLF\]|\(ref:[^)]*\)|https?:\/\/[^\s)>"']+|`[^`]*`|<\/?[a-zA-Z][^>]*>)/g;

const LINK_RE = /\[([^\]]*)\]\(([^)]+)\)/g;

/** Capitalize the first Unicode letter of a string. */
export function capitalizeFirst(text: string): string {
  if (!text) return '';
  return text.replace(/(^|\s|[“"‘(\[])(\p{Ll})/u, (m, prefix, letter) => `${prefix}${letter.toUpperCase()}`);
}

/** Sentence-case capitalization: capitalizes the first letter and letters after `.`, `!`, `?`. */
export function capitalizeSentences(text: string): string {
  if (!text) return '';
  return text.replace(
    /(^|[.!?]\s+|[.!?][\u201D"’»\])]\s+|^\s*[-*•]\s+|\n+\s*)([\u201C"'«\u2018(\[]*)(\p{Ll})/gu,
    (_m, prefix: string, openQuote: string, letter: string) => `${prefix}${openQuote}${letter.toUpperCase()}`
  );
}

/** Small words kept lowercase in title-case (unless first word). */
const LOWERCASE_WORDS = new Set(['we', 'bilen', 'üchün', 'hemde', 'ya', 'yaki']);

/** Title-case ULY text (for book titles, authors, categories, surah names). */
export function toTitleCaseUly(text: string): string {
  if (!text) return '';
  let isFirstWord = true;
  return text.replace(/([A-Za-zËÖÜëöü']+)/g, (word) => {
    const lower = word.toLowerCase();
    // Keep all-caps acronyms (AI, PDF, OCR, ULY, TTS, API, etc.) unchanged
    if (word.length >= 2 && word === word.toUpperCase() && /[A-Z]/.test(word)) {
      isFirstWord = false;
      return word;
    }
    if (!isFirstWord && LOWERCASE_WORDS.has(lower)) {
      return lower;
    }
    isFirstWord = false;
    // Handle hyphenated/apostrophe parts: capitalize first letter of word
    return word.charAt(0).toUpperCase() + word.slice(1);
  });
}

function applyCasing(text: string, options?: UeyToUlyOptions): string {
  if (!text) return '';
  if (options?.titleCase) return toTitleCaseUly(text);
  if (options?.sentenceCase) return capitalizeSentences(text);
  return text;
}

/**
 * Converts Uyghur Arabic script (UEY) text to standard 2008 ULY.
 * Safe on mixed Uyghur/English/Arabic text, URLs, {{placeholders}}, and [CRLF] tokens.
 */
export function ueyToUly(text: string, options?: UeyToUlyOptions): string {
  if (!text) return '';
  const preserveArabic = options?.preserveArabic !== false;

  // Fast path: no Arabic-script characters at all
  if (!ARABIC_SCRIPT_RE.test(text)) {
    return text;
  }

  const normalized = normalizeUyghurForTranslit(text);
  const parts = normalized.split(PROTECTED_TOKEN_RE);
  const converted = parts
    .map((part, idx) => {
      // Odd indices are protected tokens captured by PROTECTED_TOKEN_RE
      if (idx % 2 === 1) return part;
      // Also preserve markdown link targets while transliterating their display labels
      if (part.includes('](')) {
        return part.replace(LINK_RE, (_full, label: string, url: string) => {
          return `[${transliterateSegment(label, preserveArabic)}](${url})`;
        });
      }
      return transliterateSegment(part, preserveArabic);
    })
    .join('');

  return applyCasing(converted, options);
}

/**
 * Converts multi-line Markdown content (book pages, chat answers, summaries) to ULY,
 * preserving fenced code blocks, inline code, links/citations, HTML tags, tables,
 * headings, and diacriticized Arabic/Quranic lines or inline runs.
 */
export function ueyToUlyMarkdown(content: string, options?: UeyToUlyOptions): string {
  if (!content) return '';
  if (!ARABIC_SCRIPT_RE.test(content)) return content;

  const opts: UeyToUlyOptions = {
    preserveArabic: true,
    sentenceCase: true,
    ...options,
  };

  // Preserve fenced code blocks completely
  const codeBlockParts = content.split(/(```[\s\S]*?```)/g);
  return codeBlockParts
    .map((block, idx) => {
      if (idx % 2 === 1) return block;
      return block
        .split('\n')
        .map((line) => {
          const trimmed = line.trim();
          if (!trimmed || !ARABIC_SCRIPT_RE.test(line)) return line;
          return ueyToUly(line, opts);
        })
        .join('\n');
    })
    .join('');
}

/**
 * Converts standard ULY (including legacy 'é' and curly apostrophes) back to UEY
 * for searching canonical UEY backend endpoints (books, content, dictionary, etc.).
 * Leaves text that already contains Arabic-script characters untouched.
 */
export function ulyToUey(text: string): string {
  if (!text) return '';
  // If already contains Uyghur Arabic script, leave untouched (supports mixed typing / Ctrl+K)
  if (ARABIC_SCRIPT_RE.test(text)) return text;

  const normalized = text
    .replace(/[\u2018\u2019\u02BC\u0060]/g, "'")
    .replace(/É/g, 'ë')
    .replace(/é/g, 'ë')
    .toLowerCase();

  const chars = Array.from(normalized);
  const out: string[] = [];
  let prevWasLetter = false;
  let prevWasVowel = false;
  let i = 0;

  while (i < chars.length) {
    const ch = chars[i];
    const next = i + 1 < chars.length ? chars[i + 1] : '';

    // Apostrophe separator (glottal stop or digraph break)
    if (ch === "'") {
      if (LATIN_VOWELS.has(next)) {
        // After consonant + ' + vowel (e.g. qur'an -> قۇرئان)
        out.push('ئ');
        prevWasLetter = true;
        prevWasVowel = false;
      }
      // For digraph breaks (n'g, n'gh, s'h, z'h), simply consume the separator
      // so the next loop iteration maps the consonant(s) individually.
      i += 1;
      continue;
    }

    // Check 2-char digraphs (only when not broken by apostrophe, which was already consumed)
    const two = i + 1 < chars.length ? ch + next : '';
    const digraphMapped = REVERSE_DIGRAPH_MAP[two];
    if (digraphMapped) {
      out.push(digraphMapped);
      prevWasLetter = true;
      prevWasVowel = false;
      i += 2;
      continue;
    }

    // Single Latin vowel
    if (LATIN_VOWELS.has(ch)) {
      if (!prevWasLetter || prevWasVowel) {
        // Insert hamza carrier word-initially OR between two adjacent vowels (muamile -> مۇئامىلە)
        // unless we just pushed 'ئ' from an explicit apostrophe.
        if (out[out.length - 1] !== 'ئ') {
          out.push('ئ');
        }
      }
      out.push(REVERSE_SINGLE_MAP[ch]);
      prevWasLetter = true;
      prevWasVowel = true;
      i += 1;
      continue;
    }

    // Single consonant
    const mapped = REVERSE_SINGLE_MAP[ch];
    if (mapped) {
      out.push(mapped);
      prevWasLetter = true;
      prevWasVowel = false;
      i += 1;
      continue;
    }

    // Punctuation mapping back to Uyghur if desired — keep standard ASCII safe for queries
    out.push(ch);
    prevWasLetter = UYGHUR_LETTER_OR_HAMZA_RE.test(ch);
    prevWasVowel = false;
    i += 1;
  }

  return out.join('');
}

/** Convenience helper: converts text to ULY only when active language is 'uly'. */
export function toUlyForDisplay(
  text: string | null | undefined,
  language: string,
  options?: UeyToUlyOptions
): string {
  if (!text) return '';
  if (language !== 'uly') return text;
  return ueyToUly(text, options);
}
