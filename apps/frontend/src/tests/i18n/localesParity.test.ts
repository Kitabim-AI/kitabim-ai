import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import en from '../../locales/en.json';
import ug from '../../locales/ug.json';
import { getNestedTranslation } from '../../i18n/i18n';
import { formatLocalizedDateTime } from '../../utils/dateUtils';

function flattenKeys(obj: Record<string, unknown>, prefix = ''): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(obj)) {
    const full = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      Object.assign(out, flattenKeys(v as Record<string, unknown>, full));
    } else {
      out[full] = v;
    }
  }
  return out;
}

function collectSourceFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === 'tests' || entry.name === '__tests__') continue;
      results.push(...collectSourceFiles(full));
    } else if (
      (entry.name.endsWith('.ts') || entry.name.endsWith('.tsx')) &&
      !entry.name.includes('.test.')
    ) {
      results.push(full);
    }
  }
  return results;
}

describe('Frontend i18n locale parity & key coverage', () => {
  const ugFlat = flattenKeys(ug as Record<string, unknown>);
  const enFlat = flattenKeys(en as Record<string, unknown>);

  it('maintains 1-to-1 key parity between ug.json and en.json with non-empty values', () => {
    const missingInUg = Object.keys(enFlat).filter((k) => !(k in ugFlat));
    const missingInEn = Object.keys(ugFlat).filter((k) => !(k in enFlat));

    expect(missingInUg).toEqual([]);
    expect(missingInEn).toEqual([]);

    const checkLeaf = (lang: string, k: string, v: unknown) => {
      if (Array.isArray(v)) {
        expect(v.length, `${lang} array key ${k} must be non-empty`).toBeGreaterThan(0);
        for (const item of v) {
          expect(typeof item).toBe('string');
          expect((item as string).trim().length).toBeGreaterThan(0);
        }
      } else {
        expect(typeof v, `${lang} key ${k} must be string`).toBe('string');
        expect((v as string).trim().length, `${lang} key ${k} must be non-empty`).toBeGreaterThan(0);
      }
    };

    for (const [k, v] of Object.entries(ugFlat)) {
      checkLeaf('ug.json', k, v);
    }
    for (const [k, v] of Object.entries(enFlat)) {
      checkLeaf('en.json', k, v);
    }
  });

  it('resolves every static t(...) key used in src/ against both ug.json and en.json', () => {
    const srcDir = path.resolve(__dirname, '../..');
    const files = collectSourceFiles(srcDir);
    const tCallRe = /\bt\(\s*(['"])([a-zA-Z0-9_.-]+)\1/g;

    const missingUg: string[] = [];
    const missingEn: string[] = [];

    for (const file of files) {
      const content = fs.readFileSync(file, 'utf8');
      const rel = path.relative(srcDir, file);
      for (const match of content.matchAll(tCallRe)) {
        const key = match[2];
        if (!key.includes('.')) continue;
        if (getNestedTranslation(ug, key) === key) {
          missingUg.push(`${rel}: ${key}`);
        }
        if (getNestedTranslation(en, key) === key) {
          missingEn.push(`${rel}: ${key}`);
        }
      }
    }

    expect(missingUg).toEqual([]);
    expect(missingEn).toEqual([]);
  });

  it('formats Uyghur timestamps without English month or AM/PM tokens', () => {
    const formattedUg = formatLocalizedDateTime('2026-11-29T21:59:00Z', 'ug');
    expect(formattedUg).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
    expect(formattedUg).not.toMatch(/Nov|AM|PM/i);

    const formattedEn = formatLocalizedDateTime('2026-11-29T21:59:00Z', 'en');
    expect(formattedEn).toContain('2026');
  });
});
