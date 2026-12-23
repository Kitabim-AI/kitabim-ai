import type { Language } from '../i18n/i18n';

/**
 * Static Uyghur -> English display map for library book categories.
 * API filter values always stay in their canonical Uyghur form; this helper
 * is strictly for presenting readable category labels when UI language is 'en'.
 */
const CATEGORY_LABELS_EN: Record<string, string> = {
  'ئۇيغۇر ئەدەبىياتى': 'Uyghur Literature',
  'ئۇيغۇر تارىخى': 'Uyghur History',
  'ئۇيغۇر تېبابىتى': 'Uyghur Medicine',
  'ئۇيغۇرشۇناسلىق': 'Uyghur Studies',
  'ئىسلام': 'Islam',
  'تارىخ': 'History',
  'تارىخىي ئەسلىمە': 'Historical Memoirs',
  'تارىخىي قىسسە': 'Historical Novella',
  'تارىخىي پوۋېست': 'Historical Story',
  'تارىخىي داستان': 'Historical Epic',
  'تارىخىي رومان': 'Historical Novel',
  'تارىخىي ھېكايىلەر': 'Historical Tales',
  'تەزكىرىلەر': 'Biographical Chronicles',
  'ئوچېركلار': 'Essays & Sketches',
  'ئېتۇتلار': 'Etudes',
  'ئەدەبىي ئاخباراتلار': 'Literary Journalism',
  'ئەدەبىي توپلام': 'Literary Anthology',
  'ئەدەبىي خاتىرىلەر': 'Literary Notes',
  'ئەسلىمە': 'Memoirs',
  'بالىلار ئوقۇشلۇقى': "Children's Reading",
  'بالىلار ئەدەبىياتى': "Children's Literature",
  'بالىلار رومانى': "Children's Novel",
  'بالىلار ھېكايىلېرى': "Children's Stories",
  'تور كىتاب': 'Online Book',
  'داستانلار': 'Epics',
  'رومان': 'Novel',
  'ساتىرىك رومان': 'Satirical Novel',
  'ساياھەت خاتىرىسى': 'Travelogue',
  'سەھنە ئەسەرلېرى': 'Stage Plays',
  'شېئىرلار': 'Poetry',
  'فېليەتونلار': 'Feuilletons',
  'قىسسە': 'Short Story',
  'كىلاسسىك': 'Classic',
  'كىلاسسىك ئەسەرلەر': 'Classic Works',
  'لەتىپىلەر': 'Folklore & Jokes',
  'ماقال - تەمسىللەر': 'Proverbs & Sayings',
  'ماقال-تەمسىللەر': 'Proverbs & Sayings',
  'ماقالىلەر': 'Articles & Essays',
  'مەسەللەر': 'Fables',
  'نەسىرلەر': 'Prose',
  'يۇمۇرلار': 'Humor',
  'پوۋېستلار': 'Novellas',
  'پەلسەپىۋىي رومان': 'Philosophical Novel',
  'پەلسەپە': 'Philosophy',
  'چۆچەكلەر': 'Folk Tales',
  'چەتئەل ئەدەبىياتى': 'World Literature',
  'ھېكايىلەر': 'Stories',
  'مۇۋەپپەقىيەتشۇناسلىق': 'Self-Improvement',
  'بىئوگرافىيە': 'Biography',
  'تېبابەت': 'Medicine',
  'تىل': 'Language',
  'تىلشۇناسلىق': 'Linguistics',
  'پەن': 'Science',
  'مائارىپ': 'Education',
  'سەنئەت': 'Art',
  'مەدەنىيەت': 'Culture',
  'ئىقتىساد': 'Economics',
  'قانۇن': 'Law',
  'سىياسەت': 'Politics',
  'پىسخولوگىيە': 'Psychology',
};

export function getCategoryLabel(category: string, language: Language): string {
  if (!category || language !== 'en') return category;
  const trimmed = category.replace(/[\u200B\u200D\uFEFF]/g, '').trim();
  return CATEGORY_LABELS_EN[trimmed] ?? category;
}
