import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Download, Trash2, Upload } from 'lucide-react';
import { api, dateText, del, post } from '../../api';
import { t } from '../../i18n';
import type { Notify } from './types';

type OrgDocument = {
  id: string;
  kind: string;
  title: string;
  number: string;
  issued_on: string | null;
  valid_until: string | null;
  filename: string;
  download_url: string;
  expired: boolean;
  stale: boolean;
  in_packages: boolean;
};
const kindLabels: [string, string][] = [
  ['poa', t('Доверенность представителя')],
  ['appointment', t('Приказ или решение о назначении руководителя')],
  ['egrul', t('Выписка из ЕГРЮЛ или ЕГРИП')],
  ['charter', t('Устав')],
  ['other', t('Другой документ организации')],
];
const kindLabel = (kind: string) => kindLabels.find(([key]) => key === kind)?.[1] || kind;

async function fileBase64(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = '';
  for (let i = 0; i < bytes.length; i += 0x8000)
    text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

export function OrgDocuments({ notify, canEdit }: { notify: Notify; canEdit: boolean }) {
  const [items, setItems] = useState<OrgDocument[] | null>(null);
  const [kind, setKind] = useState('poa');
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api<{ items: OrgDocument[] }>('/organizations/documents')
      .then((result) => setItems(result.items))
      .catch((error) => notify(error.message, true));
  }, [notify]);
  useEffect(load, [load]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const file = data.get('file') as File | null;
    if (!file || !file.size) return;
    if (file.size > 5 * 1024 * 1024) {
      notify(t('Файл должен быть не больше 5 МБ'), true);
      return;
    }
    setBusy(true);
    try {
      await post('/organizations/documents', {
        kind,
        number: String(data.get('number') || ''),
        issued_on: data.get('issued_on') || null,
        valid_until: data.get('valid_until') || null,
        filename: file.name,
        content_base64: await fileBase64(file),
      });
      form.reset();
      notify(t('Документ добавлен. Он попадёт в пакеты для суда.'));
      load();
    } catch (error) {
      notify((error as Error).message, true);
    } finally {
      setBusy(false);
    }
  }
  function remove(item: OrgDocument) {
    if (!window.confirm(t('Удалить «{0}»?', [item.title]))) return;
    del(`/organizations/documents/${item.id}`)
      .then(() => load())
      .catch((error) => notify(error.message, true));
  }
  return (
    <section className="rc-card rc-org-docs">
      <h2>{t('Документы организации')}</h2>
      <p className="rc-muted">
        {t(
          'Загрузите один раз: доверенность, приказ о назначении руководителя, выписку из ЕГРЮЛ. Mandato сам положит действующие документы в каждый пакет для суда.'
        )}
      </p>
      {items && items.length > 0 && (
        <ul className="rc-documents">
          {items.map((item) => (
            <li key={item.id}>
              <span>
                {kindLabel(item.kind)}
                {item.number && ` № ${item.number}`}
                <small>
                  {item.valid_until && t('до {0}', [dateText(item.valid_until)])}
                  {item.issued_on && !item.valid_until && t('от {0}', [dateText(item.issued_on)])}
                  {item.expired && <b className="rc-doc-warn"> · {t('срок истёк')}</b>}
                  {item.stale && <b className="rc-doc-warn"> · {t('старше 30 дней')}</b>}
                  {item.in_packages && !item.expired && (
                    <b className="rc-doc-ok"> · {t('идёт в пакеты')}</b>
                  )}
                </small>
              </span>
              <span className="rc-doc-actions">
                <a href={item.download_url} aria-label={t('Скачать')}>
                  <Download size={14} />
                </a>
                {canEdit && (
                  <button type="button" aria-label={t('Удалить')} onClick={() => remove(item)}>
                    <Trash2 size={14} />
                  </button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {items && items.length === 0 && <p className="rc-muted">{t('Документов пока нет.')}</p>}
      {canEdit && (
        <form className="rc-org-docs-form" onSubmit={(event) => void submit(event)}>
          <label>
            {t('Документ')}
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {kindLabels.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t('Номер')}
            <input name="number" maxLength={100} />
          </label>
          <label>
            {t('Дата выдачи')}
            <input name="issued_on" type="date" />
          </label>
          {kind === 'poa' && (
            <label>
              {t('Действует до')}
              <input name="valid_until" type="date" required />
            </label>
          )}
          <label className="rc-span">
            {t('Файл: PDF, PNG или JPEG до 5 МБ')}
            <input name="file" type="file" accept=".pdf,.png,.jpg,.jpeg" required />
          </label>
          <button className="button button-dark" disabled={busy}>
            <Upload size={15} />
            {busy ? t('Загружаем…') : t('Добавить документ')}
          </button>
        </form>
      )}
    </section>
  );
}
