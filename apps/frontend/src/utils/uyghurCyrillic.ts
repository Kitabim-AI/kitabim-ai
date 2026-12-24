/**
 * Authentic Uyghur Cyrillic (USY / ug-Cyrl) transliteration engine.
 *
 * Rules grounded in official Central Asian Uyghur Cyrillic orthography
 * (Уйғур тилиниң имла луғити / Wikipedia Uyghur Cyrillic alphabet):
 * - 32-letter core mapping, distinguishing ج -> җ vs ژ -> ж.
 * - Iotated vowels: يا -> я, يۇ -> ю; keep يې -> йе, يە -> йә, يو -> йо (йол).
 * - Word-initial hamza ('ئ' + vowel): dropped (ئېلىم -> елим, ئۇيغۇر -> уйғур).
 * - Vowel + 'ئ' + vowel: omit hard sign (муамилә, саәт, аилә, муәллим, қаидә).
 * - Consonant + 'ئ' + vowel: hard sign 'ъ' (қуръан, мәсъул, сүръәт, җәмъий).
 * - Keeps «» (native Cyrillic typographic quotes); converts ،؛؟ and digits ٠-٩.
 * - Preserves diacriticized Arabic/Quranic runs (word-by-word), URLs, ref: links,
 *   fenced code blocks, inline code, HTML tags, {{placeholders}}, and [CRLF].
 */

import {
  capitalizeSentences,
  normalizeUyghurForTranslit,
  toTitleCaseUly,
  UeyToUlyOptions,
} from './uyghurTranslit';

export type UeyToCyrOptions = UeyToUlyOptions;

const UYGHUR_VOWELS = new Set(['ا', 'ە', 'ې', 'ى', 'و', 'ۇ', 'ۆ', 'ۈ']);
const ARABIC_SCRIPT_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/;
const ARABIC_DIACRITIC_RE = /[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]/;
const ARABIC_ONLY_LETTERS_RE = /[ثذصضطظع]/;

const CYR_CHAR_MAP: Record<string, string> = {
  'ا': 'а',
  'ە': 'ә',
  'ب': 'б',
  'پ': 'п',
  'ت': 'т',
  'ج': 'җ',
  'چ': 'ч',
  'خ': 'х',
  'د': 'д',
  'ر': 'р',
  'ز': 'з',
  'ژ': 'ж',
  'س': 'с',
  'ش': 'ш',
  'غ': 'ғ',
  'ف': 'ф',
  'ق': 'қ',
  'ك': 'к',
  'گ': 'г',
  'ڭ': 'ң',
  'ل': 'л',
  'م': 'м',
  'ن': 'н',
  'ھ': 'һ',
  'و': 'о',
  'ۇ': 'у',
  'ۆ': 'ө',
  'ۈ': 'ү',
  'ۋ': 'в',
  'ې': 'е',
  'ى': 'и',
  'ي': 'й',
  // Punctuation (keep native Cyrillic «» and ‹›)
  '،': ',',
  '؛': ';',
  '؟': '?',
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
  // Extended Arabic-Indic digits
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

const REVERSE_CYR_MAP: Record<string, string> = {
  а: 'ا',
  ә: 'ە',
  б: 'ب',
  п: 'پ',
  т: 'ت',
  җ: 'ج',
  ч: 'چ',
  х: 'خ',
  д: 'د',
  р: 'ر',
  з: 'ز',
  ж: 'ژ',
  с: 'س',
  ш: 'ش',
  ғ: 'غ',
  ф: 'ف',
  қ: 'ق',
  к: 'ك',
  г: 'گ',
  ң: 'ڭ',
  л: 'ل',
  м: 'م',
  н: 'ن',
  һ: 'ھ',
  о: 'و',
  у: 'ۇ',
  ө: 'ۆ',
  ү: 'ۈ',
  в: 'ۋ',
  е: 'ې',
  э: 'ە',
  и: 'ى',
  й: 'ي',
};

const CYR_VOWELS = new Set(['а', 'ә', 'е', 'э', 'и', 'о', 'ө', 'у', 'ү']);
const PROTECTED_TOKEN_RE =
  /(\{\{[^}]+\}\}|\[CRLF\]|\(ref:[^)]*\)|https?:\/\/[^\s)>"']+|`[^`]*`|<\/?[a-zA-Z][^>]*>)/g;
const LINK_RE = /\[([^\]]*)\]\(([^)]+)\)/g;

const CYR_LOWERCASE_WORDS = new Set(['вә', 'билән', 'үчүн', 'һәмдә', 'я', 'яки']);

function isUyghurChar(ch: string): boolean {
  return ch === 'ئ' || UYGHUR_VOWELS.has(ch) || (ch in CYR_CHAR_MAP && ARABIC_SCRIPT_RE.test(ch));
}

function isArabicWord(word: string): boolean {
  if (!ARABIC_SCRIPT_RE.test(word)) return false;
  return ARABIC_DIACRITIC_RE.test(word) || ARABIC_ONLY_LETTERS_RE.test(word);
}

function transliterateCyrChars(input: string): string {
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
        continue;
      }
      if (UYGHUR_VOWELS.has(prev) && nextIsVowel) {
        // Authentic USY omits ъ between two vowels (муамилә, саәт, аилә, муәллим)
        continue;
      }
      if (nextIsVowel) {
        // Consonant + ئ + vowel uses hard sign ъ (қуръан, мәсъул, сүръәт, җәмъий)
        out.push('ъ');
        continue;
      }
      continue;
    }

    // Standard Uyghur Cyrillic iotated vowels: يا -> я, يۇ -> ю
    // Keep يې -> йе, يە -> йә, يو -> йо (йол)
    if (ch === 'ي') {
      if (next === 'ا') {
        out.push('я');
        i += 1;
        continue;
      }
      if (next === 'ۇ') {
        out.push('ю');
        i += 1;
        continue;
      }
    }

    const mapped = CYR_CHAR_MAP[ch];
    out.push(mapped !== undefined ? mapped : ch);
  }

  return out.join('');
}

function transliterateCyrSegment(segment: string, preserveArabic: boolean): string {
  if (!segment) return '';

  if (preserveArabic && (ARABIC_DIACRITIC_RE.test(segment) || ARABIC_ONLY_LETTERS_RE.test(segment))) {
    const tokens = segment.split(/(\s+|[()«»""''„“”‘’.,:;!?،؛؟\[\]{}]+)/);
    return tokens
      .map((tok) => {
        if (!tok) return tok;
        if (isArabicWord(tok)) return tok;
        return transliterateCyrChars(tok);
      })
      .join('');
  }

  return transliterateCyrChars(segment);
}

/** Title-case Cyrillic ULY-style text (handles both Cyrillic & embedded Latin acronyms). */
export function toTitleCaseCyr(text: string): string {
  if (!text) return '';
  let isFirstWord = true;
  return text.replace(/([A-Za-zА-Яа-яӘәҒғҖҗҚқҢңӨөҮүҺһЁё]+)/g, (word) => {
    const lower = word.toLowerCase();
    if (word.length >= 2 && word === word.toUpperCase() && /[A-ZА-ЯӘҒҖҚҢӨҮҺЁ]/.test(word)) {
      isFirstWord = false;
      return word;
    }
    if (!isFirstWord && CYR_LOWERCASE_WORDS.has(lower)) {
      return lower;
    }
    isFirstWord = false;
    return word.charAt(0).toUpperCase() + word.slice(1);
  });
}

/**
 * Convert Uyghur Arabic script (UEY) text to authentic Uyghur Cyrillic (USY / ug-Cyrl).
 */
export function ueyToCyr(text: string, options?: UeyToCyrOptions): string {
  if (!text) return '';
  const preserveArabic = options?.preserveArabic !== false;

  if (!ARABIC_SCRIPT_RE.test(text)) {
    return text;
  }

  const normalized = normalizeUyghurForTranslit(text);
  const parts = normalized.split(PROTECTED_TOKEN_RE);
  const converted = parts
    .map((part, idx) => {
      if (idx % 2 === 1) return part;
      if (part.includes('](')) {
        return part.replace(LINK_RE, (_full, label: string, url: string) => {
          return `[${transliterateCyrSegment(label, preserveArabic)}](${url})`;
        });
      }
      return transliterateCyrSegment(part, preserveArabic);
    })
    .join('');

  if (options?.titleCase) return toTitleCaseCyr(converted);
  if (options?.sentenceCase) return capitalizeSentences(converted);
  return converted;
}

/**
 * Convert multi-line Markdown content to Uyghur Cyrillic while preserving fenced code blocks,
 * inline code, links/citation targets, HTML tags, tables, headings, and Arabic/Quranic words.
 */
export function ueyToCyrMarkdown(content: string, options?: UeyToCyrOptions): string {
  if (!content) return '';
  if (!ARABIC_SCRIPT_RE.test(content)) return content;

  const opts: UeyToCyrOptions = {
    preserveArabic: true,
    sentenceCase: true,
    ...options,
  };

  const codeBlockParts = content.split(/(```[\s\S]*?```)/g);
  return codeBlockParts
    .map((block, idx) => {
      if (idx % 2 === 1) return block;
      return block
        .split('\n')
        .map((line) => {
          if (!line.trim() || !ARABIC_SCRIPT_RE.test(line)) return line;
          return ueyToCyr(line, opts);
        })
        .join('\n');
    })
    .join('');
}

/**
 * Convert Uyghur Cyrillic user input back to canonical UEY for backend search & RAG.
 * Leaves text that already contains Arabic-script characters untouched.
 */
export function cyrToUey(text: string): string {
  if (!text) return '';
  if (ARABIC_SCRIPT_RE.test(text)) return text;

  const normalized = text.replace(/[\u2018\u2019\u02BC`']/g, 'ъ').toLowerCase();
  const chars = Array.from(normalized);
  const out: string[] = [];
  let prevWasLetter = false;
  let prevWasVowel = false;

  for (let i = 0; i < chars.length; i++) {
    const ch = chars[i];
    const next = i + 1 < chars.length ? chars[i + 1] : '';

    if (ch === 'ъ') {
      if (CYR_VOWELS.has(next) || next === 'я' || next === 'ю' || next === 'ё') {
        out.push('ئ');
        prevWasLetter = true;
        prevWasVowel = false;
      }
      continue;
    }
    if (ch === 'ь') {
      continue;
    }
    if (ch === 'я') {
      out.push('ي', 'ا');
      prevWasLetter = true;
      prevWasVowel = true;
      continue;
    }
    if (ch === 'ю') {
      out.push('ي', 'ۇ');
      prevWasLetter = true;
      prevWasVowel = true;
      continue;
    }
    if (ch === 'ё') {
      out.push('ي', 'و');
      prevWasLetter = true;
      prevWasVowel = true;
      continue;
    }
    if (ch === 'щ') {
      out.push('ش', 'چ');
      prevWasLetter = true;
      prevWasVowel = false;
      continue;
    }
    if (ch === 'ц') {
      out.push('ت', 'س');
      prevWasLetter = true;
      prevWasVowel = false;
      continue;
    }
    if (CYR_VOWELS.has(ch)) {
      if ((!prevWasLetter || prevWasVowel) && out[out.length - 1] !== 'ئ') {
        out.push('ئ');
      }
      out.push(REVERSE_CYR_MAP[ch]);
      prevWasLetter = true;
      prevWasVowel = true;
      continue;
    }
    const mapped = REVERSE_CYR_MAP[ch];
    if (mapped) {
      out.push(mapped);
      prevWasLetter = true;
      prevWasVowel = false;
      continue;
    }

    out.push(ch);
    prevWasLetter = false;
    prevWasVowel = false;
  }

  return out.join('');
}

// Re-export for convenience where callers share options
export { toTitleCaseUly };
