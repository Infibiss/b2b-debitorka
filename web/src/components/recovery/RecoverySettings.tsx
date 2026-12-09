import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, del, money, post, put, toKopeks } from '../../api';
import { t } from '../../i18n';
import { useLeaveGuard } from '../../navigation';
import type { FinancingRequest, Meta, Notify } from './types';
import { ReportSchedules } from './ReportSchedules';
import { VariablePicker } from './VariablePicker';

const orgFields: [string, string][] = [
  ['full_name', t('Полное наименование')],
  ['inn', t('ИНН')],
  ['ogrn', t('ОГРН или ОГРНИП')],
  ['legal_address', t('Юридический адрес')],
  ['signatory', t('Кто подписывает: должность и ФИО')],
  ['poa_number', t('Номер доверенности представителя')],
];

export function OrganizationForm({ notify, onSaved }: { notify: Notify; onSaved: () => void }) {
  const [form, setForm] = useState<Record<string, string> | null>(null);
  const [looking, setLooking] = useState(false);
  function fillByInn() {
    const inn = (form?.inn || '').trim();
    if (!/^(\d{10}|\d{12})$/.test(inn)) {
      notify(t('Введите ИНН: 10 цифр для организации или 12 для ИП'), true);
      return;
    }
    setLooking(true);
    api<Record<string, string>>(`/recovery/organization/lookup?inn=${inn}`)
      .then((found) => {
        setForm((current) => ({
          ...current,
          ...Object.fromEntries(
            ['full_name', 'ogrn', 'legal_address', 'signatory']
              .filter((key) => found[key])
              .map((key) => [key, found[key]])
          ),
        }));
        notify(
          found.state && found.state !== 'ACTIVE'
            ? t('Реквизиты заполнены. Внимание: по реестру организация не действует.')
            : t('Реквизиты заполнены из реестра. Проверьте и сохраните.'),
          Boolean(found.state && found.state !== 'ACTIVE')
        );
      })
      .catch((error) => notify(error.message, true))
      .finally(() => setLooking(false));
  }
  useEffect(() => {
    api<Record<string, string>>('/recovery/organization')
      .then(setForm)
      .catch((error) => notify(error.message, true));
  }, [notify]);
  if (!form) return <div className="rc-empty">{t('Загружаем…')}</div>;
  function submit(event: FormEvent) {
    event.preventDefault();
    const { poa_valid_until, ...rest } = form!;
    put('/recovery/organization', { ...rest, ...(poa_valid_until ? { poa_valid_until } : {}) })
      .then(() => {
        notify(t('Реквизиты сохранены'));
        onSaved();
      })
      .catch((error) => notify(error.message, true));
  }
  return (
    <form className="rc-details rc-card" onSubmit={submit}>
      <h2>{t('Реквизиты компании')}</h2>
      {orgFields.map(([key, label]) => (
        <label key={key}>
          {label}
          <span className={key === 'inn' ? 'rc-inn-row' : undefined}>
            <input
              value={form[key] ?? ''}
              inputMode={key === 'inn' || key === 'ogrn' ? 'numeric' : undefined}
              onChange={(e) => setForm({ ...form, [key]: e.target.value })}
            />
            {key === 'inn' && (
              <button
                type="button"
                className="button button-outline"
                disabled={looking}
                onClick={fillByInn}
              >
                {looking ? t('Ищем…') : t('Заполнить по ИНН')}
              </button>
            )}
          </span>
        </label>
      ))}
      <label>
        {t('Доверенность действует до')}
        <input
          type="date"
          value={form.poa_valid_until ?? ''}
          onChange={(e) => setForm({ ...form, poa_valid_until: e.target.value })}
        />
      </label>
      <label className="rc-span">
        {t('Банковские реквизиты')}
        <textarea
          rows={3}
          value={form.bank_details ?? ''}
          onChange={(e) => setForm({ ...form, bank_details: e.target.value })}
        />
      </label>
      <button className="button button-dark">{t('Сохранить')}</button>
    </form>
  );
}

type Channel = { enabled: boolean; min_amount: number; repeat_days: number };
type Automation = {
  enabled: boolean;
  min_amount: number;
  max_amount: number;
  start_after_overdue_days: number;
  claim_after_overdue_days: number;
  auto_prepare_claim: boolean;
  payment_control_days: number;
  pretrial_days: number;
  channels: Record<'email' | 'voice' | 'sms' | 'post', Channel>;
  weekdays: number[];
  start_hour: number;
  end_hour: number;
  mail_connected?: boolean;
  month_days: number[];
  claim_tiers: { min_amount: number; kind: 'claim_soft' | 'claim' | 'claim_final' }[];
  auto_to_court: boolean;
  court_min_amount: number;
  auto_enforcement: boolean;
  auto_archive_paid: boolean;
  reminder_subject?: string;
  reminder_body?: string;
};
const tierNames = {
  claim_soft: t('Мягкое уведомление'),
  claim: t('Претензия'),
  claim_final: t('Последняя претензия'),
};
const channelNames: Record<keyof Automation['channels'], string> = {
  email: t('Электронная почта'),
  voice: t('Голосовой звонок'),
  sms: t('SMS'),
  post: t('Заказное письмо'),
};
const days = [t('Пн'), t('Вт'), t('Ср'), t('Чт'), t('Пт'), t('Сб'), t('Вс')];

export function AutomationForm({ notify, onSaved }: { notify: Notify; onSaved: () => void }) {
  const [form, setForm] = useState<Automation | null>(null);
  useEffect(() => {
    api<Automation>('/recovery/automation')
      .then(setForm)
      .catch((error) => notify(error.message, true));
  }, [notify]);
  if (!form) return <div className="rc-empty">{t('Загружаем…')}</div>;
  const number = (key: keyof Automation) => (
    <input
      type="number"
      min={0}
      value={form[key] as number}
      onChange={(e) => setForm({ ...form, [key]: Number(e.target.value) })}
    />
  );
  function submit(event: FormEvent) {
    event.preventDefault();
    const { mail_connected: _ignored, ...body } = form!;
    put<Automation>('/recovery/automation', body)
      .then((saved) => {
        setForm(saved);
        notify(t('Правила сохранены'));
        onSaved();
      })
      .catch((error) => notify(error.message, true));
  }
  return (
    <form className="rc-settings rc-card" onSubmit={submit}>
      <h2>{t('Правила автоматизации')}</h2>
      <p className="rc-muted">
        {t(
          'Система работает только в этих рамках. В суд дело уходит автоматически, только если вы включите это ниже; иначе решает руководитель.'
        )}
      </p>
      <label className="rc-check">
        <input
          type="checkbox"
          checked={form.enabled}
          onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
        />
        {t('Включить автоматизацию')}
      </label>
      {!form.mail_connected && (
        <p className="rc-note">
          {t('Почта не подключена: письма не будут уходить, пока вы её не подключите.')}
        </p>
      )}
      <div className="rc-grid">
        <label>
          {t('Работать с долгами от, ₽')}
          <input
            value={form.min_amount / 100}
            onChange={(e) => setForm({ ...form, min_amount: toKopeks(e.target.value || '0') })}
          />
        </label>
        <label>
          {t('до, ₽')}
          <input
            value={form.max_amount / 100}
            onChange={(e) => setForm({ ...form, max_amount: toKopeks(e.target.value || '0') })}
          />
        </label>
        <label>
          {t('Начинать напоминания после просрочки, дней')}
          {number('start_after_overdue_days')}
        </label>
        <label>
          {t('Готовить претензию после просрочки, дней')}
          {number('claim_after_overdue_days')}
        </label>
        <label>
          {t('Контроль обещания: дней после даты')}
          {number('payment_control_days')}
        </label>
        <label>
          {t('Срок ответа на претензию, дней')}
          {number('pretrial_days')}
        </label>
      </div>
      <label className="rc-check">
        <input
          type="checkbox"
          checked={form.auto_prepare_claim}
          onChange={(e) => setForm({ ...form, auto_prepare_claim: e.target.checked })}
        />
        {t('Готовить претензии автоматически')}
      </label>
      <h3>{t('Тексты по сумме долга')}</h3>
      <p className="rc-muted">
        {t('Чем больше долг, тем строже письмо. Без правил уходит обычная претензия.')}
      </p>
      {(['claim_soft', 'claim', 'claim_final'] as const).map((kind) => {
        const tier = form.claim_tiers.find((item) => item.kind === kind);
        const others = form.claim_tiers.filter((item) => item.kind !== kind);
        return (
          <div className="rc-tier" key={kind}>
            <label className="rc-check">
              <input
                type="checkbox"
                checked={Boolean(tier)}
                onChange={(e) =>
                  setForm({
                    ...form,
                    claim_tiers: e.target.checked ? [...others, { kind, min_amount: 0 }] : others,
                  })
                }
              />
              {tierNames[kind]}
            </label>
            {tier && (
              <label>
                {t('от, ₽')}
                <input
                  value={tier.min_amount / 100}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      claim_tiers: [
                        ...others,
                        { kind, min_amount: toKopeks(e.target.value || '0') },
                      ],
                    })
                  }
                />
              </label>
            )}
          </div>
        );
      })}
      <h3>{t('Суд и исполнение')}</h3>
      <label className="rc-check">
        <input
          type="checkbox"
          checked={form.auto_to_court}
          onChange={(e) => setForm({ ...form, auto_to_court: e.target.checked })}
        />
        {t(
          'Передавать в суд автоматически, когда истёк срок ответа на претензию и документы готовы'
        )}
      </label>
      {form.auto_to_court && (
        <div className="rc-grid">
          <label>
            {t('Только для долгов от, ₽')}
            <input
              value={form.court_min_amount / 100}
              onChange={(e) =>
                setForm({ ...form, court_min_amount: toKopeks(e.target.value || '0') })
              }
            />
          </label>
        </div>
      )}
      <label className="rc-check">
        <input
          type="checkbox"
          checked={form.auto_enforcement}
          onChange={(e) => setForm({ ...form, auto_enforcement: e.target.checked })}
        />
        {t(
          'Переводить в исполнение, когда решение вступило в силу или истёк срок возражений на приказ'
        )}
      </label>
      <label className="rc-check">
        <input
          type="checkbox"
          checked={form.auto_archive_paid}
          onChange={(e) => setForm({ ...form, auto_archive_paid: e.target.checked })}
        />
        {t('Убирать оплаченных должников в архив')}
      </label>
      <h3>{t('Каналы')}</h3>
      <table className="rc-table">
        <thead>
          <tr>
            <th>{t('Канал')}</th>
            <th>{t('Включён')}</th>
            <th>{t('От суммы, ₽')}</th>
            <th>{t('Повтор, дней')}</th>
          </tr>
        </thead>
        <tbody>
          {(Object.keys(channelNames) as (keyof Automation['channels'])[]).map((key) => {
            const row = form.channels[key];
            const set = (patch: Partial<Channel>) =>
              setForm({ ...form, channels: { ...form.channels, [key]: { ...row, ...patch } } });
            const live = key === 'email';
            return (
              <tr key={key}>
                <td>
                  {channelNames[key]}
                  {!live && <small>{t('Подключается по заявке')}</small>}
                </td>
                <td>
                  <input
                    type="checkbox"
                    disabled={!live}
                    aria-label={channelNames[key]}
                    checked={row.enabled}
                    onChange={(e) => set({ enabled: e.target.checked })}
                  />
                </td>
                <td>
                  <input
                    aria-label={t('От суммы, ₽')}
                    value={row.min_amount / 100}
                    onChange={(e) => set({ min_amount: toKopeks(e.target.value || '0') })}
                  />
                </td>
                <td>
                  <input
                    aria-label={t('Повтор, дней')}
                    type="number"
                    min={1}
                    max={90}
                    value={row.repeat_days}
                    onChange={(e) => set({ repeat_days: Number(e.target.value) })}
                  />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h3>{t('Текст напоминания на почту')}</h3>
      <p className="rc-muted">
        {t(
          'Оставьте пустым, чтобы отправлять стандартный текст. Подстановки: {документ}, {счета}, {сумма}, {реквизиты}, {компания}.'
        )}
      </p>
      <div className="rc-grid">
        <label className="rc-span">
          {t('Тема')}
          <input
            value={form.reminder_subject ?? ''}
            placeholder={t('Напоминание об оплате {документ}')}
            maxLength={300}
            onChange={(e) => setForm({ ...form, reminder_subject: e.target.value })}
          />
        </label>
        <label className="rc-span">
          {t('Текст письма')}
          <textarea
            rows={6}
            value={form.reminder_body ?? ''}
            maxLength={3000}
            placeholder={t(
              'Здравствуйте!\n\nПросим уточнить дату оплаты:\n{счета}\n\nЕсли платёж уже отправлен, сообщите его реквизиты для сверки.'
            )}
            onChange={(e) => setForm({ ...form, reminder_body: e.target.value })}
          />
        </label>
      </div>
      <h3>{t('Расписание')}</h3>
      <div className="rc-weekdays">
        {days.map((label, index) => (
          <label key={label} className="rc-check">
            <input
              type="checkbox"
              checked={form.weekdays.includes(index)}
              onChange={(e) =>
                setForm({
                  ...form,
                  weekdays: e.target.checked
                    ? [...form.weekdays, index].sort()
                    : form.weekdays.filter((day) => day !== index),
                })
              }
            />
            {label}
          </label>
        ))}
      </div>
      <div className="rc-grid">
        <label className="rc-span">
          {t('Только в эти числа месяца (через запятую, пусто — каждый день)')}
          <input
            value={form.month_days.join(', ')}
            onChange={(e) =>
              setForm({
                ...form,
                month_days: e.target.value
                  .split(',')
                  .map((part) => Number(part.trim()))
                  .filter((day) => day >= 1 && day <= 31),
              })
            }
          />
        </label>
        <label>
          {t('С часа')}
          {number('start_hour')}
        </label>
        <label>
          {t('До часа')}
          {number('end_hour')}
        </label>
      </div>
      <button className="button button-dark">{t('Утвердить правила')}</button>
    </form>
  );
}

type Template = { kind: string; title: string; stage: string; body: string; default_body: string };
type CustomTemplate = {
  id: string;
  title: string;
  stage: string;
  heading: string;
  address: string;
  body: string;
};
const stageTitles: Record<string, string> = {
  pretrial: t('Досудебная работа'),
  court: t('Суд'),
  enforcement: t('Исполнение'),
};
const blankCustom = { title: '', stage: 'pretrial', heading: '', address: '', body: '' };
type CustomDraft = typeof blankCustom & { id?: string };
const UNSAVED = t('Изменения в шаблоне не сохранены. Уйти без сохранения?');

type Preview = {
  heading: string;
  address: string;
  body: string;
  missing: { key: string; label: string }[];
};

/** Tries the text being edited on one debtor: what the document will say, and what is still empty. */
function TemplatePreview({
  text,
  notify,
}: {
  text: { heading?: string; address?: string; body: string };
  notify: Notify;
}) {
  const [debtors, setDebtors] = useState<{ id: string; name: string }[]>([]);
  const [debtor, setDebtor] = useState('');
  const [result, setResult] = useState<Preview | null>(null);
  useEffect(() => {
    api<{ items: { id: string; name: string; archived: boolean }[] }>('/recovery/debtors')
      .then((list) => {
        const open = list.items.filter((item) => !item.archived);
        setDebtors(open);
        setDebtor((current) => current || open[0]?.id || '');
      })
      .catch(() => setDebtors([]));
  }, []);
  useEffect(() => setResult(null), [text.heading, text.address, text.body]);
  if (!debtors.length) return null;
  function run() {
    post<Preview>('/recovery/templates/preview', { debtor_id: debtor, ...text })
      .then(setResult)
      .catch((error) => notify((error as Error).message, true));
  }
  return (
    <div className="rc-preview">
      <div className="rc-preview-bar">
        <label>
          {t('Проверить на должнике')}
          <select value={debtor} onChange={(e) => setDebtor(e.target.value)}>
            {debtors.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="button button-outline" onClick={run}>
          {t('Показать документ')}
        </button>
      </div>
      {result && (
        <div className="rc-preview-result" aria-label={t('Документ с данными должника')}>
          {result.missing.length > 0 && (
            <p className="rc-preview-missing">
              {t('Пусто у этого должника: {0}', [
                result.missing.map((row) => t(row.label)).join(', '),
              ])}
            </p>
          )}
          {result.address && <pre className="rc-preview-address">{result.address}</pre>}
          {result.heading && <strong>{result.heading}</strong>}
          <pre>{result.body}</pre>
        </div>
      )}
    </div>
  );
}

function CustomTemplates({ meta, notify }: { meta: Meta; notify: Notify }) {
  const [items, setItems] = useState<CustomTemplate[]>([]);
  const [draft, setDraft] = useState<CustomDraft | null>(null);
  const [original, setOriginal] = useState<CustomDraft | null>(null);
  const bodyField = useRef<HTMLTextAreaElement>(null);
  const dirty = Boolean(draft && JSON.stringify(draft) !== JSON.stringify(original));
  useLeaveGuard(dirty ? UNSAVED : null);
  function edit(next: CustomDraft | null) {
    setDraft(next);
    setOriginal(next);
  }
  function cancel() {
    if (dirty && !window.confirm(UNSAVED)) return;
    edit(null);
  }
  const load = () =>
    api<{ items: CustomTemplate[] }>('/recovery/custom-templates')
      .then((result) => setItems(result.items))
      .catch((error) => notify(error.message, true));
  useEffect(() => {
    void load();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    const { id, ...body } = draft;
    (id ? put(`/recovery/custom-templates/${id}`, body) : post('/recovery/custom-templates', body))
      .then(() => {
        edit(null);
        notify(t('Шаблон сохранён'));
        return load();
      })
      .catch((error) => notify(error.message, true));
  }
  return (
    <section className="rc-card">
      <div className="rc-card-head">
        <h2>{t('Мои документы')}</h2>
        {!draft && (
          <button className="button button-outline" onClick={() => edit(blankCustom)}>
            {t('Новый документ')}
          </button>
        )}
      </div>
      {items.length === 0 && !draft && (
        <p className="rc-muted">
          {t('Свои документы появятся в карточке должника на выбранном этапе.')}
        </p>
      )}
      <ul className="rc-documents">
        {items.map((row) => (
          <li key={row.id}>
            <span>
              {row.title} · {stageTitles[row.stage]}
            </span>
            <span className="rc-action-buttons">
              <button
                className="wf-text-button"
                onClick={() => {
                  if (dirty && !window.confirm(UNSAVED)) return;
                  edit({
                    id: row.id,
                    title: row.title,
                    stage: row.stage,
                    heading: row.heading,
                    address: row.address,
                    body: row.body,
                  });
                }}
              >
                {t('Изменить')}
              </button>
              <button
                className="wf-text-button"
                onClick={() => {
                  if (!window.confirm(t('Удалить документ «{0}»?', [row.title]))) return;
                  void del(`/recovery/custom-templates/${row.id}`)
                    .then(() => {
                      if (draft?.id === row.id) edit(null);
                      return load();
                    })
                    .catch((error) => notify(error.message, true));
                }}
              >
                {t('Удалить')}
              </button>
            </span>
          </li>
        ))}
      </ul>
      {draft && (
        <form className="rc-details" onSubmit={submit}>
          <label>
            {t('Название')}
            <input
              required
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
          </label>
          <label>
            {t('Этап')}
            <select
              value={draft.stage}
              onChange={(e) => setDraft({ ...draft, stage: e.target.value })}
            >
              {Object.entries(stageTitles).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="rc-span">
            {t('Заголовок документа')}
            <input
              required
              value={draft.heading}
              onChange={(e) => setDraft({ ...draft, heading: e.target.value })}
            />
          </label>
          <label className="rc-span">
            {t('Кому и от кого')}
            <textarea
              rows={3}
              value={draft.address}
              onChange={(e) => setDraft({ ...draft, address: e.target.value })}
            />
          </label>
          <label className="rc-span">
            {t('Текст')}
            <textarea
              ref={bodyField}
              required
              rows={10}
              value={draft.body}
              onChange={(e) => setDraft({ ...draft, body: e.target.value })}
            />
          </label>
          <div className="rc-span">
            <VariablePicker
              variables={meta.variables}
              target={bodyField}
              value={draft.body}
              onChange={(body) => setDraft({ ...draft, body })}
            />
          </div>
          <div className="rc-span">
            <TemplatePreview
              text={{ heading: draft.heading, address: draft.address, body: draft.body }}
              notify={notify}
            />
          </div>
          <div className="rc-action-buttons rc-span">
            <button className="button button-dark">
              {draft.id ? t('Сохранить изменения') : t('Сохранить')}
            </button>
            <button type="button" className="button button-outline" onClick={cancel}>
              {t('Отмена')}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

export function TemplatesDesk({ meta, notify }: { meta: Meta; notify: Notify }) {
  const [items, setItems] = useState<Template[]>([]);
  const [kind, setKind] = useState('claim');
  const [body, setBody] = useState('');
  const editor = useRef<HTMLTextAreaElement>(null);
  const load = () =>
    api<{ items: Template[] }>('/recovery/templates')
      .then((result) => {
        setItems(result.items);
        setBody(result.items.find((row) => row.kind === kind)?.body ?? '');
      })
      .catch((error) => notify(error.message, true));
  useEffect(() => {
    void load();
  }, [kind]); // eslint-disable-line react-hooks/exhaustive-deps
  const current = items.find((row) => row.kind === kind);
  const dirty = Boolean(current && body !== current.body);
  useLeaveGuard(dirty ? UNSAVED : null);
  function choose(next: string) {
    if (next === kind || (dirty && !window.confirm(UNSAVED))) return;
    setKind(next);
  }
  return (
    <div className="rc-page">
      <header className="rc-head">
        <div>
          <h1>{t('Шаблоны документов')}</h1>
        </div>
      </header>
      <div className="rc-template">
        <nav aria-label={t('Шаблоны')}>
          {items.map((row) => (
            <button
              key={row.kind}
              className={row.kind === kind ? 'active' : ''}
              onClick={() => choose(row.kind)}
            >
              {t(row.title)}
            </button>
          ))}
        </nav>
        <section className="rc-card rc-template-editor">
          <div className="rc-template-text">
            <textarea
              ref={editor}
              rows={18}
              value={body}
              aria-label={t('Текст шаблона')}
              onChange={(e) => setBody(e.target.value)}
            />
          </div>
          <VariablePicker
            variables={meta.variables}
            target={editor}
            value={body}
            onChange={setBody}
          />
          <div className="rc-action-buttons">
            <button
              className="button button-dark"
              onClick={() =>
                put(`/recovery/templates/${kind}`, { body })
                  .then(() => {
                    setItems(items.map((row) => (row.kind === kind ? { ...row, body } : row)));
                    notify(t('Шаблон сохранён'));
                  })
                  .catch((error) => notify(error.message, true))
              }
            >
              {t('Сохранить')}
            </button>
            {current && current.body !== current.default_body && (
              <button
                className="button button-outline"
                onClick={() => void del(`/recovery/templates/${kind}`).then(load)}
              >
                {t('Вернуть исходный')}
              </button>
            )}
            {dirty && <span className="rc-muted">{t('Есть несохранённые изменения')}</span>}
          </div>
          <TemplatePreview text={{ body }} notify={notify} />
        </section>
      </div>
      <CustomTemplates meta={meta} notify={notify} />
    </div>
  );
}

export function FinancingDesk({ notify, isManager }: { notify: Notify; isManager: boolean }) {
  const [items, setItems] = useState<FinancingRequest[] | null>(null);
  const load = () =>
    api<{ items: FinancingRequest[] }>('/financing/requests')
      .then((result) => setItems(result.items))
      .catch((error) => notify(error.message, true));
  useEffect(() => {
    void load();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="rc-page">
      <header className="rc-head">
        <div>
          <h1>{t('Финансирование')}</h1>
          <p>
            {t('Деньги сейчас, пока должник не заплатил. Партнёр получает возврат из поступлений.')}
          </p>
        </div>
      </header>
      {items?.length === 0 && (
        <div className="rc-empty">
          {t('Заявок пока нет. Откройте карточку должника и выберите подходящий вариант.')}
        </div>
      )}
      {!!items?.length && (
        <div className="rc-table-wrap">
          <table className="rc-table">
            <thead>
              <tr>
                <th>{t('Должник')}</th>
                <th>{t('Продукт')}</th>
                <th className="rc-num">{t('Сумма')}</th>
                <th>{t('Статус')}</th>
                <th className="rc-num">{t('Осталось вернуть')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr key={row.id}>
                  <td>{row.debtor_name}</td>
                  <td>{t(row.product_name)}</td>
                  <td className="rc-num">{money(row.amount, true)}</td>
                  <td>{t(row.status_label)}</td>
                  <td className="rc-num">
                    {row.remaining_amount == null ? '—' : money(row.remaining_amount, true)}
                  </td>
                  <td>
                    {isManager && ['requested', 'in_review', 'offer'].includes(row.status) && (
                      <button
                        className="wf-text-button"
                        onClick={() =>
                          post(`/financing/requests/${row.id}/withdraw`)
                            .then(load)
                            .catch((error) => notify(error.message, true))
                        }
                      >
                        {t('Отозвать')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

type Report = {
  recovered_amount: number;
  duties_paid_amount: number;
  stages: { stage: string; count: number; amount: number }[];
  by_status: { status: string; label: string; count: number; amount: number }[];
};

type SavedReport = {
  id: string;
  name: string;
  columns: string[];
  stage: string;
  min_days: number;
  shared: boolean;
  mine: boolean;
};
const reportQuery = (columns: string[], stage: string, minDays: string | number) =>
  new URLSearchParams({ columns: columns.join(','), stage, min_days: String(minDays || 0) });

function ReportBuilder({ notify }: { notify: Notify }) {
  const [options, setOptions] = useState<{ key: string; label: string }[]>([]);
  const [columns, setColumns] = useState(['name', 'inn', 'stage', 'status', 'balance', 'days']);
  const [stage, setStage] = useState('');
  const [minDays, setMinDays] = useState('0');
  const [saved, setSaved] = useState<SavedReport[]>([]);
  const [name, setName] = useState('');
  const [shared, setShared] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const loadSaved = () =>
    api<{ items: SavedReport[] }>('/recovery/saved-reports')
      .then((result) => setSaved(result.items))
      .catch((error) => notify(error.message, true));
  useEffect(() => {
    api<{ items: { key: string; label: string }[] }>('/recovery/report/columns')
      .then((result) => setOptions(result.items))
      .catch((error) => notify(error.message, true));
    void loadSaved();
  }, [notify]); // eslint-disable-line react-hooks/exhaustive-deps
  const query = reportQuery(columns, stage, minDays);
  const current = saved.find((item) => item.id === openId) ?? null;
  function open(item: SavedReport) {
    setOpenId(item.id);
    setName(item.name);
    setShared(item.shared);
    setColumns(item.columns);
    setStage(item.stage);
    setMinDays(String(item.min_days));
  }
  async function save(asNew: boolean) {
    const body = {
      name: name.trim(),
      columns,
      stage,
      min_days: Number(minDays) || 0,
      shared,
    };
    if (!body.name) return notify(t('Укажите название отчёта'), true);
    if (!columns.length) return notify(t('Выберите хотя бы одну колонку'), true);
    try {
      if (current && !asNew) await put(`/recovery/saved-reports/${current.id}`, body);
      else setOpenId((await post<{ id: string }>('/recovery/saved-reports', body)).id);
      notify(t('Отчёт сохранён'));
      await loadSaved();
    } catch (error) {
      notify((error as Error).message, true);
    }
  }
  async function remove(item: SavedReport) {
    if (!window.confirm(t('Удалить отчёт «{0}»?', [item.name]))) return;
    try {
      await del(`/recovery/saved-reports/${item.id}`);
      if (openId === item.id) setOpenId(null);
      await loadSaved();
    } catch (error) {
      notify((error as Error).message, true);
    }
  }
  return (
    <section className="rc-card">
      <h2>{t('Свой отчёт')}</h2>
      <div className="rc-grid">
        <label>
          {t('Этап')}
          <select value={stage} onChange={(e) => setStage(e.target.value)}>
            <option value="">{t('Все этапы')}</option>
            {Object.entries(stageTitles).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('Просрочка от, дней')}
          <input value={minDays} inputMode="numeric" onChange={(e) => setMinDays(e.target.value)} />
        </label>
      </div>
      <div className="rc-report-columns">
        {options.map((option) => (
          <label key={option.key} className="rc-check">
            <input
              type="checkbox"
              checked={columns.includes(option.key)}
              onChange={(e) =>
                setColumns(
                  e.target.checked
                    ? [...columns, option.key]
                    : columns.filter((key) => key !== option.key)
                )
              }
            />
            {t(option.label)}
          </label>
        ))}
      </div>
      <div className="rc-action-buttons">
        <a className="button button-dark" href={`/api/recovery/report/build.csv?${query}`}>
          {t('Скачать отчёт')}
        </a>
        <a className="button button-outline" href="/api/recovery/report/aging.csv">
          {t('Скачать долг по срокам')}
        </a>
      </div>
      <div className="rc-saved-form">
        <label>
          {t('Название отчёта')}
          <input
            value={name}
            maxLength={120}
            placeholder={t('Например, «Просрочка больше 60 дней»')}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="rc-check">
          <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
          {t('Видят все сотрудники')}
        </label>
        <div className="rc-action-buttons">
          <button type="button" className="button button-outline" onClick={() => void save(false)}>
            {current ? t('Сохранить изменения') : t('Сохранить отчёт')}
          </button>
          {current && (
            <button type="button" className="wf-text-button" onClick={() => void save(true)}>
              {t('Сохранить как новый')}
            </button>
          )}
        </div>
      </div>
      {saved.length > 0 && (
        <div className="rc-saved-list" aria-label={t('Сохранённые отчёты')}>
          <h3>{t('Сохранённые отчёты')}</h3>
          <ul className="rc-documents">
            {saved.map((item) => (
              <li key={item.id} className={item.id === openId ? 'active' : ''}>
                <div>
                  <strong>{item.name}</strong>
                  <small>
                    {t('Колонок: {0}', [item.columns.length])}
                    {item.stage ? ` · ${stageTitles[item.stage] ?? item.stage}` : ''}
                    {item.min_days ? ` · ${t('от {0} дн.', [item.min_days])}` : ''}
                    {item.shared ? ` · ${t('для всех')}` : ''}
                  </small>
                </div>
                <div className="rc-action-buttons">
                  <button
                    type="button"
                    className="button button-outline"
                    onClick={() => open(item)}
                  >
                    {t('Открыть')}
                  </button>
                  <a
                    className="button button-outline"
                    href={`/api/recovery/report/build.csv?${reportQuery(item.columns, item.stage, item.min_days)}`}
                  >
                    {t('Скачать')}
                  </a>
                  <button
                    type="button"
                    className="wf-text-button"
                    aria-label={t('Удалить отчёт «{0}»', [item.name])}
                    onClick={() => void remove(item)}
                  >
                    {t('Удалить')}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export function ReportsDesk({ notify }: { notify: Notify }) {
  const [report, setReport] = useState<Report | null>(null);
  useEffect(() => {
    api<Report>('/recovery/report')
      .then(setReport)
      .catch((error) => notify(error.message, true));
  }, [notify]);
  if (!report) return <div className="rc-empty">{t('Загружаем…')}</div>;
  return (
    <div className="rc-page">
      <header className="rc-head">
        <div>
          <h1>{t('Отчёты')}</h1>
        </div>
      </header>
      <ReportBuilder notify={notify} />
      <ReportSchedules notify={notify} />
      <section className="rc-kpis rc-kpis-even">
        <div>
          <span>{t('Получено оплат')}</span>
          <strong>{money(report.recovered_amount, true)}</strong>
        </div>
        <div>
          <span>{t('Оплачено госпошлин')}</span>
          <strong>{money(report.duties_paid_amount, true)}</strong>
        </div>
      </section>
      <section className="rc-card">
        <h2>{t('Должники по статусам')}</h2>
        {report.by_status.length === 0 ? (
          <p className="rc-muted">
            {t('Пока ничего нет: таблица заполнится, когда появятся должники.')}
          </p>
        ) : (
          <div className="rc-table-wrap">
            <table className="rc-table rc-status-table">
              <thead>
                <tr>
                  <th>{t('Статус')}</th>
                  <th className="rc-num">{t('Должников')}</th>
                  <th className="rc-num">{t('Сумма')}</th>
                </tr>
              </thead>
              <tbody>
                {report.by_status.map((row) => (
                  <tr key={row.status}>
                    <td>{t(row.label)}</td>
                    <td className="rc-num">{row.count}</td>
                    <td className="rc-num">{money(row.amount, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
