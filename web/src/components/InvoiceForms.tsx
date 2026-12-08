import { t } from '../i18n';
import { useRef, useState, type FormEvent } from 'react';
import { Upload, Download, Check, AlertCircle, FileSpreadsheet, ArrowRight } from 'lucide-react';
import { Dialog } from './Dialog';
import { post, today, toKopeks, money, type Invoice } from '../api';
export function CreateInvoice({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.currentTarget));
    setError('');
    setBusy(true);
    try {
      await post('/invoices', { ...data, amount: toKopeks(String(data.amount)) });
      onDone();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title={t('Новый счёт')} onClose={onClose}>
      <p className="dialog-intro">
        {t('Добавьте неоплаченный счёт. Дальнейшая работа будет храниться в его карточке.')}
      </p>
      <form onSubmit={submit} className="form-grid">
        <label className="field full-width">
          {t('Контрагент')}
          <input required name="company" placeholder={t('ООО «Северстрой»')} maxLength={160} />
        </label>
        <label className="field">
          {t('ИНН')}
          <input
            name="inn"
            inputMode="numeric"
            pattern="[0-9]{10}|[0-9]{12}|^$"
            placeholder={t('10 или 12 цифр')}
            maxLength={12}
          />
        </label>
        <label className="field">
          {t('Почта покупателя')}
          <input type="email" name="email" placeholder="buh@company.ru" />
        </label>
        <label className="field">
          {t('Номер счёта')}
          <input required name="number" placeholder={t('СЧ-417')} maxLength={80} />
        </label>
        <label className="field">
          {t('Сумма')}
          <input
            required
            name="amount"
            inputMode="decimal"
            type="text"
            placeholder="480000,00"
            pattern="[0-9]+([,.][0-9]{1,2})?"
          />
        </label>
        <label className="field">
          {t('Дата счёта')}
          <input required type="date" name="issued_on" defaultValue={today()} />
        </label>
        <label className="field">
          {t('Оплатить до')}
          <input required type="date" name="due_on" defaultValue={today()} />
        </label>
        {error && (
          <p className="form-error full-width" role="alert">
            {error}
          </p>
        )}
        <div className="dialog-actions full-width">
          <button className="button button-outline" type="button" onClick={onClose}>
            {t('Отмена')}
          </button>
          <button className="button button-dark" disabled={busy} type="submit">
            {busy ? t('Сохраняем…') : t('Добавить счёт')}
            <Check size={16} />
          </button>
        </div>
      </form>
    </Dialog>
  );
}
const template = t(
  'контрагент;инн;email;номер;дата;срок;сумма\nООО «Покупатель»;7701234567;buh@example.ru;СЧ-001;01.10.2026;15.10.2026;150000,00\n'
);
export function downloadTemplate() {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff' + template], { type: 'text/csv;charset=utf-8' }));
  a.download = 'mandato-template.csv';
  a.click();
  URL.revokeObjectURL(a.href);
}
type RegisterSource = { format: 'csv' | 'xlsx'; content: string };
type RegisterOptions = {
  sheet?: string | null;
  header_row?: number | null;
  mapping?: Record<string, number> | null;
};
type RegisterPreview = {
  items: Partial<Invoice>[];
  errors: { row: number; message: string }[];
  duplicate_count: number;
  columns: { index: number; header: string; sample: string }[];
  mapping: Record<string, number>;
  header_row: number;
  sheets: string[];
  sheet: string | null;
  mapping_required: boolean;
  profile_applied: boolean;
  writ_count?: number;
};
const registerFields = [
  'company',
  'inn',
  'email',
  'number',
  'issued_on',
  'due_on',
  'amount',
  'paid_amount',
  'balance',
  'notes',
  'writ_number',
  'writ_on',
  'case_number',
  'in_force_on',
  'award_amount',
];
const requiredFields = new Set(['company', 'number', 'issued_on', 'due_on', 'amount']);
function fieldLabel(key: string) {
  return (
    {
      company: t('Контрагент'),
      inn: t('ИНН'),
      email: t('Email'),
      number: t('Номер счёта'),
      issued_on: t('Дата счёта'),
      due_on: t('Срок оплаты'),
      amount: t('Сумма'),
      paid_amount: t('Оплачено'),
      balance: t('Остаток'),
      notes: t('Примечание'),
      currency: t('Валюта'),
      writ_number: t('Номер исполнительного листа'),
      writ_on: t('Дата листа'),
      case_number: t('Номер дела'),
      in_force_on: t('Решение вступило в силу'),
      award_amount: t('Присуждено'),
    } as Record<string, string>
  )[key];
}
function toBase64(buffer: ArrayBuffer) {
  const bytes = new Uint8Array(buffer);
  let text = '';
  for (let i = 0; i < bytes.length; i += 0x8000)
    text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}
async function readRegister(file: File): Promise<RegisterSource> {
  if (/\.xls$/i.test(file.name))
    throw new Error(t('Старый формат .xls не поддерживается. Сохраните файл как .xlsx или CSV.'));
  const buffer = await file.arrayBuffer();
  if (/\.xlsx$/i.test(file.name)) return { format: 'xlsx', content: toBase64(buffer) };
  // 1С often saves CSV in Windows-1251; UTF-8 is tried first and must decode cleanly.
  try {
    return { format: 'csv', content: new TextDecoder('utf-8', { fatal: true }).decode(buffer) };
  } catch {
    return { format: 'csv', content: new TextDecoder('windows-1251').decode(buffer) };
  }
}
export function ImportInvoices({
  onClose,
  onDone,
}: {
  onClose: () => void;
  onDone: (message?: string, warning?: boolean) => void;
}) {
  const fileRef = useRef<HTMLInputElement>(null),
    [source, setSource] = useState<RegisterSource | null>(null),
    [options, setOptions] = useState<RegisterOptions>({}),
    [name, setName] = useState(''),
    [preview, setPreview] = useState<RegisterPreview | null>(null),
    [showColumns, setShowColumns] = useState(false),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  async function check(nextSource: RegisterSource, nextOptions: RegisterOptions) {
    setBusy(true);
    setError('');
    try {
      const result = await post<RegisterPreview>('/invoices/import/preview', {
        ...nextSource,
        ...nextOptions,
      });
      setSource(nextSource);
      setOptions(nextOptions);
      setPreview(result);
      if (result.mapping_required) setShowColumns(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function readFile(file?: File) {
    if (!file) return;
    setError('');
    setPreview(null);
    setSource(null);
    setShowColumns(false);
    if (file.size > 2 * 1024 * 1024) {
      setError(t('Файл больше 2 МБ. Разделите реестр на несколько файлов.'));
      return;
    }
    setName(file.name);
    try {
      await check(await readRegister(file), {});
    } catch (e) {
      setError((e as Error).message);
    }
  }
  function choose(field: string, value: string) {
    if (!source || !preview) return;
    const mapping = Object.fromEntries(
      Object.entries(preview.mapping).filter(
        ([key, index]) => key !== field && String(index) !== value
      )
    );
    if (value !== '') mapping[field] = Number(value);
    void check(source, { ...options, header_row: preview.header_row, mapping });
  }
  async function submit() {
    if (!source || !preview) return;
    setBusy(true);
    setError('');
    try {
      const result = await post<{
        imported: number;
        skipped: number;
        writs?: number;
        writ_errors?: { writ_number: string; message: string }[];
      }>('/invoices/import', {
        ...source,
        sheet: options.sheet ?? null,
        header_row: preview.header_row,
        mapping: preview.mapping,
      });
      const failed = result.writ_errors ?? [];
      onDone(
        failed.length
          ? t('Реестр загружен, но не все листы применены: {0}', [
              failed.map((row) => `${row.writ_number} — ${t(row.message)}`).join('; '),
            ])
          : result.writs
            ? t('Реестр загружен. Должников с исполнительным листом: {0}', [result.writs])
            : undefined,
        failed.length > 0
      );
      if (result.imported === 0) setError(t('Все счета уже существуют.'));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const used = new Set(Object.values(preview?.mapping || {})),
    unused = (preview?.columns || []).filter((column) => column.header && !used.has(column.index)),
    fields = registerFields.concat(preview && 'currency' in preview.mapping ? ['currency'] : []);
  return (
    <Dialog title={t('Импорт реестра')} onClose={onClose} wide>
      <p className="dialog-intro">
        {t(
          'Загрузите реестр из Excel или CSV. Мы сами найдём строку с заголовками, предложим, какой столбец что означает, и проверим даты, суммы и повторы до сохранения.'
        )}
      </p>
      <button className="template-download" onClick={downloadTemplate}>
        <Download size={15} />
        {t('Скачать пример реестра')}
        <ArrowRight size={14} />
      </button>
      <label className={`upload-zone ${busy ? 'is-busy' : ''}`}>
        <Upload size={29} />
        <strong>
          {busy ? t('Проверяем реестр…') : name || t('Выберите файл или перетащите сюда')}
        </strong>
        <span>{t('Excel (.xlsx) или CSV · до 2 МБ')}</span>
        <input
          ref={fileRef}
          type="file"
          accept=".xlsx,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
          onChange={(e) => void readFile(e.target.files?.[0])}
        />
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {preview && source && preview.columns.length > 0 && (
        <section className="import-mapping" aria-label={t('Столбцы файла')}>
          <div className="import-mapping-head">
            <strong>{t('Столбцы файла')}</strong>
            {!showColumns && (
              <button
                type="button"
                className="import-mapping-edit"
                onClick={() => setShowColumns(true)}
              >
                {t('Изменить')}
              </button>
            )}
          </div>
          <p>
            {preview.profile_applied
              ? t('Применили сохранённую настройку для этой выгрузки.')
              : preview.mapping_required
                ? t(
                    'Проверьте, какой столбец что означает. Настройку запомним для следующих загрузок.'
                  )
                : t('Столбцы определены по заголовкам.')}
          </p>
          {showColumns && (
            <>
              <div className="import-mapping-options">
                {preview.sheets.length > 1 && (
                  <label>
                    <span>{t('Лист Excel')}</span>
                    <select
                      value={preview.sheet || ''}
                      disabled={busy}
                      onChange={(e) => void check(source, { sheet: e.target.value })}
                    >
                      {preview.sheets.map((sheet) => (
                        <option key={sheet}>{sheet}</option>
                      ))}
                    </select>
                  </label>
                )}
                <label>
                  <span>{t('Заголовки в строке')}</span>
                  <input
                    type="number"
                    min={1}
                    max={1000}
                    value={preview.header_row}
                    disabled={busy}
                    onChange={(e) => {
                      const row = Number(e.target.value);
                      if (row >= 1) void check(source, { sheet: options.sheet, header_row: row });
                    }}
                  />
                </label>
              </div>
              <div className="import-mapping-grid">
                {fields.map((field) => (
                  <label key={field}>
                    <span>
                      {fieldLabel(field)}
                      {requiredFields.has(field) && <i aria-hidden="true"> *</i>}
                    </span>
                    <select
                      value={preview.mapping[field] ?? ''}
                      disabled={busy}
                      onChange={(e) => choose(field, e.target.value)}
                    >
                      <option value="">{t('Не загружать')}</option>
                      {preview.columns.map((column) => (
                        <option key={column.index} value={column.index}>
                          {(column.header || `${t('Столбец')} ${column.index + 1}`) +
                            (column.sample ? ` — ${column.sample}` : '')}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
              {unused.length > 0 && (
                <p className="import-unused">
                  {t('Не загружаем')}: {unused.map((column) => column.header).join(', ')}
                </p>
              )}
            </>
          )}
        </section>
      )}
      {preview && (
        <div className="import-preview">
          <div className="import-summary">
            <span>
              <FileSpreadsheet size={15} />
              {preview.items.length} {t('счетов в файле')}
            </span>
            {(preview.writ_count ?? 0) > 0 && (
              <span>{t('с исполнительным листом: {0}', [preview.writ_count ?? 0])}</span>
            )}
            {preview.duplicate_count > 0 && (
              <span className="duplicate-note">
                {preview.duplicate_count} {t('повторов — пропустим')}
              </span>
            )}
          </div>
          {preview.errors.length > 0 ? (
            <div className="import-errors" role="alert">
              <strong>
                <AlertCircle size={15} />
                {t('Есть ошибки в реестре')}
              </strong>
              {preview.errors.slice(0, 8).map((e, i) => (
                <p key={i}>
                  {t('Строка')} {e.row}: {e.message}
                </p>
              ))}
            </div>
          ) : (
            <div className="import-list">
              {preview.items.slice(0, 5).map((item, i) => (
                <div key={i}>
                  <span>
                    {item.company}
                    <small>{item.number}</small>
                  </span>
                  <b>{money(item.amount || 0)}</b>
                </div>
              ))}
              {preview.items.length > 5 && (
                <p>
                  {t('И ещё')} {preview.items.length - 5} {t('счетов')}
                </p>
              )}
            </div>
          )}
        </div>
      )}
      <div className="dialog-actions">
        <button className="button button-outline" onClick={onClose}>
          {t('Отмена')}
        </button>
        <button
          disabled={!preview || preview.errors.length > 0 || preview.items.length === 0 || busy}
          className="button button-dark"
          onClick={() => void submit()}
        >
          {t('Импортировать')}
          <Check size={16} />
        </button>
      </div>
    </Dialog>
  );
}
