import { useEffect, useState, type FormEvent } from 'react';
import { api, del, post, put } from '../../api';
import { t } from '../../i18n';
import type { Notify } from './types';

type Contact = {
  id: string | null;
  kind: 'email' | 'phone';
  value: string;
  role: string;
  name: string;
  actual: boolean;
  bounced_at: string | null;
  note: string;
  for_letters: boolean;
};
type Contacts = { items: Contact[]; mailing_email: string };
const blank = { kind: 'email' as Contact['kind'], value: '', role: '', name: '' };

/** Everyone to write or call at the debtor; one email gets the letters, others are kept for people. */
export function ContactsPanel({
  debtorId,
  notify,
  onChanged,
}: {
  debtorId: string;
  notify: Notify;
  onChanged: () => void;
}) {
  const [data, setData] = useState<Contacts | null>(null);
  const [form, setForm] = useState(blank);
  const [adding, setAdding] = useState(false);
  const base = `/recovery/debtors/${debtorId}/contacts`;
  useEffect(() => {
    api<Contacts>(base)
      .then(setData)
      .catch((error) => notify(error.message, true));
  }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  function apply(request: Promise<Contacts>, message: string) {
    request
      .then((result) => {
        setData(result);
        notify(message);
        onChanged();
      })
      .catch((error) => notify(error.message, true));
  }
  function body(row: Contact, actual: boolean) {
    return {
      kind: row.kind,
      value: row.value,
      role: row.role,
      name: row.name,
      note: row.note,
      actual,
    };
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    apply(post<Contacts>(base, form), t('Контакт добавлен'));
    setForm(blank);
    setAdding(false);
  }
  if (!data) return null;
  return (
    <div className="rc-contacts">
      {data.items.length === 0 && <p className="rc-muted">{t('Контактов пока нет.')}</p>}
      <ul aria-label={t('Контакты должника')}>
        {data.items.map((row) => (
          <li key={row.kind + row.value} className={row.actual ? '' : 'is-off'}>
            <div>
              <strong>{row.value}</strong>
              <span className="rc-muted">
                {[row.role && t(row.role), row.name].filter(Boolean).join(' · ')}
              </span>
              <span className="rc-contact-tags">
                {row.for_letters && <span className="rc-chip">{t('Для писем')}</span>}
                {row.bounced_at && (
                  <span className="rc-chip rc-chip-danger">{t('Письмо не доставлено')}</span>
                )}
                {!row.actual && !row.bounced_at && (
                  <span className="rc-chip rc-chip-warn">{t('Не актуален')}</span>
                )}
              </span>
            </div>
            <span className="rc-action-buttons">
              {row.kind === 'email' && row.actual && !row.for_letters && (
                <button
                  type="button"
                  className="wf-text-button"
                  onClick={() =>
                    apply(
                      row.id
                        ? post<Contacts>(`${base}/${row.id}/for-letters`)
                        : post<Contacts>(`${base}?for_letters=true`, body(row, true)),
                      t('Письма пойдут на {0}', [row.value])
                    )
                  }
                >
                  {t('Писать сюда')}
                </button>
              )}
              {row.id && (
                <button
                  type="button"
                  className="wf-text-button"
                  onClick={() =>
                    apply(
                      put<Contacts>(`${base}/${row.id}`, body(row, !row.actual)),
                      row.actual
                        ? t('Контакт отмечен как не актуальный')
                        : t('Контакт снова актуален')
                    )
                  }
                >
                  {row.actual ? t('Не актуален') : t('Актуален')}
                </button>
              )}
              {row.id && !row.for_letters && (
                <button
                  type="button"
                  className="wf-text-button"
                  onClick={() => {
                    if (!window.confirm(t('Удалить контакт {0}?', [row.value]))) return;
                    apply(del<Contacts>(`${base}/${row.id}`), t('Контакт удалён'));
                  }}
                >
                  {t('Удалить')}
                </button>
              )}
            </span>
          </li>
        ))}
      </ul>
      {!data.mailing_email && (
        <p className="rc-note">{t('Адрес для писем не выбран: напоминания не отправляются.')}</p>
      )}
      {adding ? (
        <form className="rc-details" onSubmit={submit}>
          <label>
            {t('Тип')}
            <select
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value as Contact['kind'] })}
            >
              <option value="email">{t('Почта')}</option>
              <option value="phone">{t('Телефон')}</option>
            </select>
          </label>
          <label>
            {form.kind === 'email' ? t('Адрес почты') : t('Номер телефона')}
            <input
              required
              type={form.kind === 'email' ? 'email' : 'tel'}
              value={form.value}
              onChange={(e) => setForm({ ...form, value: e.target.value })}
            />
          </label>
          <label>
            {t('Роль')}
            <input
              list="contact-roles"
              value={form.role}
              onChange={(e) => setForm({ ...form, role: e.target.value })}
            />
            <datalist id="contact-roles">
              <option value={t('Бухгалтерия')} />
              <option value={t('Директор')} />
              <option value={t('Юрист')} />
              <option value={t('Связное лицо')} />
            </datalist>
          </label>
          <label>
            {t('Имя')}
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          <div className="rc-action-buttons rc-span">
            <button className="button button-outline">{t('Добавить')}</button>
            <button type="button" className="wf-text-button" onClick={() => setAdding(false)}>
              {t('Отмена')}
            </button>
          </div>
        </form>
      ) : (
        <button type="button" className="button button-outline" onClick={() => setAdding(true)}>
          {t('Добавить контакт')}
        </button>
      )}
    </div>
  );
}
