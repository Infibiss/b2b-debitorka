import { useMemo, useState, type RefObject } from 'react';
import { Plus, Search } from 'lucide-react';
import { t } from '../../i18n';

/** Template variables by meaning, inserted at the cursor with one click. */
const GROUPS: [string, (key: string) => boolean][] = [
  [t('Мы'), (key) => key.startsWith('creditor.')],
  [t('Должник'), (key) => key.startsWith('debtor.') || ['contact_person', 'cedent'].includes(key)],
  [
    t('Долг и суммы'),
    (key) =>
      [
        'contract',
        'performance_documents',
        'invoices',
        'principal',
        'balance',
        'balance_words',
        'interest_text',
        'calculation',
        'law_articles',
        'claim_total',
        'claim_total_words',
        'duty',
        'order_duty',
      ].includes(key),
  ],
  [
    t('Даты и претензия'),
    (key) =>
      [
        'today',
        'pay_by',
        'pretrial_days',
        'claim_sent_on',
        'claim_reference',
        'copy_reference',
      ].includes(key),
  ],
  [
    t('Суд'),
    (key) =>
      key.startsWith('court.') ||
      [
        'case_number',
        'act_on',
        'decision_on',
        'in_force_on',
        'award_total',
        'award_recovered',
      ].includes(key),
  ],
  [
    t('Исполнение'),
    (key) =>
      key.startsWith('writ_') ||
      key.startsWith('bank.') ||
      key.startsWith('fssp.') ||
      key.startsWith('fns.') ||
      key.startsWith('ip_') ||
      ['bailiff', 'enforcement_amount'].includes(key),
  ],
];

export function insertAtCursor(
  field: HTMLTextAreaElement | null,
  value: string,
  text: string,
  apply: (next: string) => void
) {
  const start = field?.selectionStart ?? value.length;
  const end = field?.selectionEnd ?? value.length;
  apply(value.slice(0, start) + text + value.slice(end));
  requestAnimationFrame(() => {
    if (!field) return;
    field.focus();
    field.setSelectionRange(start + text.length, start + text.length);
  });
}

export function VariablePicker({
  variables,
  target,
  value,
  onChange,
}: {
  variables: Record<string, string>;
  target: RefObject<HTMLTextAreaElement | null>;
  value: string;
  onChange: (next: string) => void;
}) {
  const [query, setQuery] = useState('');
  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const entries = Object.entries(variables).filter(
      ([key, label]) =>
        !needle || key.toLowerCase().includes(needle) || t(label).toLowerCase().includes(needle)
    );
    const used = new Set<string>();
    const result = GROUPS.map(([title, match]) => {
      const items = entries.filter(([key]) => match(key));
      items.forEach(([key]) => used.add(key));
      return [title, items] as const;
    });
    const rest = entries.filter(([key]) => !used.has(key));
    if (rest.length) result.push([t('Другое'), rest] as const);
    return result.filter(([, items]) => items.length);
  }, [variables, query]);
  return (
    <aside className="rc-var-picker" aria-label={t('Переменные')}>
      <div className="rc-var-head">
        <strong>{t('Переменные')}</strong>
        <span>{t('Нажмите, чтобы вставить в текст')}</span>
      </div>
      <label className="rc-var-search">
        <Search size={15} aria-hidden="true" />
        <input
          type="search"
          value={query}
          placeholder={t('Найти переменную')}
          aria-label={t('Найти переменную')}
          onChange={(e) => setQuery(e.target.value)}
        />
      </label>
      <div className="rc-var-groups">
        {groups.map(([title, items]) => (
          <section key={title}>
            <h4>{title}</h4>
            <ul>
              {items.map(([key, label]) => (
                <li key={key}>
                  <button
                    type="button"
                    title={`{{${key}}}`}
                    onClick={() => insertAtCursor(target.current, value, `{{${key}}}`, onChange)}
                  >
                    <Plus size={13} aria-hidden="true" />
                    {t(label)}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
        {!groups.length && <p className="rc-muted">{t('Ничего не нашлось')}</p>}
      </div>
    </aside>
  );
}
