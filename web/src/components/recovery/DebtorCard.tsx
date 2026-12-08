import { CaseScope, caseQuery } from './CaseScope';
import { useRouteField } from '../../navigation';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowLeft, Circle, CircleAlert, CircleCheck, CircleDot, Download } from 'lucide-react';
import { api, dateText, money, patch, post, today, toKopeks } from '../../api';
import { t } from '../../i18n';
import { ConversationPanel, EvidencePanel } from './DebtorExtras';
import { RegisterPanel } from './RegisterPanel';
import { ContactsPanel } from './ContactsPanel';
import { WritMoney } from './WritMoney';
import { stageNames } from './RecoveryHome';
import type { DebtorDetail, FinancingOffer, Meta, Notify } from './types';

type Tab =
  | 'overview'
  | 'invoices'
  | 'documents'
  | 'conversation'
  | 'cases'
  | 'financing'
  | 'history';
const tabs: [Tab, string][] = [
  ['overview', t('Обзор')],
  ['invoices', t('Счета')],
  ['documents', t('Документы')],
  ['conversation', t('Переписка')],
  ['cases', t('Суд и взыскание')],
  ['financing', t('Финансирование')],
  ['history', t('История')],
];
const fieldLabels: Record<string, string> = {
  note: t('Комментарий'),
  reference: t('Номер или ссылка на подтверждение'),
  case_number: t('Номер дела'),
  promise_date: t('Дата обещанной оплаты'),
  sent_on: t('Дата отправки'),
  filed_on: t('Дата подачи'),
  act_on: t('Дата документа'),
  route: t('Маршрут'),
  writ_on: t('Дата выдачи листа'),
  award_amount: t('Присуждено всего, ₽'),
  court_name: t('Суд, выдавший лист'),
};
// The same field means different things in different steps.
const actionFieldLabels: Record<string, Record<string, string>> = {
  writ_in_hand: {
    reference: t('Серия и номер листа или номер приказа'),
    act_on: t('Дата вступления акта в силу'),
  },
  writ_received: { reference: t('Серия и номер листа'), act_on: t('Дата выдачи листа') },
  recall_bank: { act_on: t('Дата, когда лист вернулся') },
  bank_returned: { act_on: t('Дата возврата листа'), note: t('Причина возврата') },
  ip_opened: { reference: t('Номер исполнительного производства'), act_on: t('Дата возбуждения') },
  ip_ended: { act_on: t('Дата окончания'), note: t('Основание окончания') },
  in_force: { act_on: t('Дата вступления в силу') },
};
const actionHints: Record<string, string> = {
  writ_in_hand: t(
    'Для долга, по которому суд уже прошёл: претензия и пошлина не нужны. Сумма — всё, что присудил суд: долг, проценты, неустойка и пошлина.'
  ),
  recall_bank: t(
    'Отметьте, когда оригинал листа вернулся из банка: срок предъявления начнётся заново.'
  ),
  ip_ended: t('Лист вернулся от пристава: срок предъявления начнётся заново с этой даты.'),
};
const optionalFields: Record<string, string[]> = { writ_in_hand: ['court_name'] };
const routeNames: Record<string, string> = {
  court_order: t('Судебный приказ'),
  statement_of_claim: t('Исковое заявление'),
};
const dateFields = new Set(['promise_date', 'sent_on', 'filed_on', 'act_on', 'writ_on']);
const moneyFields = new Set(['award_amount']);

function ActionForm({
  action,
  meta,
  defaultRoute,
  onCancel,
  onSubmit,
}: {
  action: string;
  meta: Meta;
  defaultRoute: string;
  onCancel: () => void;
  onSubmit: (values: Record<string, string>) => Promise<void>;
}) {
  const required = meta.actions[action].required;
  const optional = optionalFields[action] ?? [];
  const label = (key: string) => actionFieldLabels[action]?.[key] ?? fieldLabels[key] ?? key;
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      [...required, ...optional].map((key) => [
        key,
        key === 'route' ? defaultRoute : dateFields.has(key) ? today() : '',
      ])
    )
  );
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await onSubmit(values);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="rc-action-form" onSubmit={(e) => void submit(e)}>
      <h3>{t(meta.action_labels[action])}</h3>
      {actionHints[action] && <p className="rc-muted">{actionHints[action]}</p>}
      {[...required, ...optional].map((key) => (
        <label key={key}>
          {label(key)}
          {key === 'route' ? (
            <select
              value={values[key]}
              onChange={(e) => setValues({ ...values, [key]: e.target.value })}
            >
              {Object.entries(routeNames).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          ) : (
            <input
              required={!optional.includes(key)}
              inputMode={moneyFields.has(key) ? 'decimal' : undefined}
              type={dateFields.has(key) ? 'date' : 'text'}
              value={values[key]}
              onChange={(e) => setValues({ ...values, [key]: e.target.value })}
            />
          )}
        </label>
      ))}
      <div className="rc-action-buttons">
        <button className="button button-dark" disabled={busy}>
          {t('Подтвердить')}
        </button>
        <button type="button" className="button button-outline" onClick={onCancel}>
          {t('Отмена')}
        </button>
      </div>
    </form>
  );
}

type Court = { name: string; address: string; phone: string; email: string; site: string };

function DetailsForm({
  debtor,
  notify,
  onSaved,
}: {
  debtor: DebtorDetail;
  notify: Notify;
  onSaved: () => void;
}) {
  const empty = {
    legal_address: '',
    ogrn: '',
    contract: '',
    performance_documents: '',
    penalty_percent: '',
    penalty_clause: '',
    penalty_cap_percent: '',
    court_name: '',
    court_address: '',
    bank_name: '',
    contact_person: '',
    phone: '',
    cedent: '',
    bank_bik: '',
    bank_address: '',
    bank_account: '',
    fssp_office: '',
    fssp_address: '',
    bailiff: '',
    ip_number: '',
    fns_office: '',
  };
  // Only the editable fields go back: court facts and the award stay on the server.
  const initial = {
    ...(Object.fromEntries(
      Object.keys(empty).map((key) => [key, String(debtor.details[key] ?? '')])
    ) as typeof empty),
    custom_status: debtor.custom_status,
  };
  const [form, setForm] = useState(initial);
  const [looking, setLooking] = useState(false);
  const [courts, setCourts] = useState<Court[]>([]);
  useEffect(() => {
    api<{ items: Court[] }>('/recovery/courts')
      .then((result) => setCourts(result.items))
      .catch(() => setCourts([]));
  }, []);
  function courtByAddress() {
    api<{ match: Court | null }>(
      '/recovery/courts?address=' + encodeURIComponent(form.legal_address)
    )
      .then(({ match }) => {
        if (!match) {
          notify(t('По адресу суд не определился: выберите его из списка.'), true);
          return;
        }
        setForm((current) => ({
          ...current,
          court_name: match.name,
          court_address: match.address,
        }));
        notify(
          t('Суд по адресу должника: {0}. Если в договоре указан другой суд, впишите его.', [
            match.name,
          ])
        );
      })
      .catch((error) => notify(error.message, true));
  }
  function fillByInn() {
    setLooking(true);
    api<Record<string, string>>(`/recovery/organization/lookup?inn=${debtor.inn}`)
      .then((found) => {
        setForm((current) => ({
          ...current,
          legal_address: found.legal_address || current.legal_address,
          ogrn: found.ogrn || current.ogrn,
          contact_person: current.contact_person || found.signatory || '',
          fns_office: current.fns_office || found.fns_office || '',
          court_name: current.court_name || found.court_name || '',
          court_address: current.court_name ? current.court_address : found.court_address || '',
        }));
        notify(
          found.state && found.state !== 'ACTIVE'
            ? t(
                'Данные заполнены. Внимание: по реестру должник не действует — проверьте, есть ли смысл взыскивать.'
              )
            : t('Адрес и ОГРН заполнены из реестра. Проверьте и сохраните.'),
          Boolean(found.state && found.state !== 'ACTIVE')
        );
      })
      .catch((error) => notify(error.message, true))
      .finally(() => setLooking(false));
  }
  const rows: [keyof typeof form, string][] = [
    ['legal_address', t('Юридический адрес должника')],
    ['ogrn', t('ОГРН должника')],
    ['contract', t('Договор: номер и дата')],
    ['performance_documents', t('Акты, УПД, накладные')],
    ['court_name', t('Арбитражный суд')],
    ['court_address', t('Адрес суда')],
    ['bank_name', t('Банк должника')],
    ['contact_person', t('Контактное лицо')],
    ['phone', t('Телефон')],
    ['cedent', t('Первоначальный кредитор (при цессии)')],
    ['custom_status', t('Мой статус')],
  ];
  const penaltyRows: [keyof typeof form, string, string?][] = [
    ['penalty_percent', t('Неустойка, % в день'), 'decimal'],
    ['penalty_clause', t('Пункт договора о неустойке')],
    ['penalty_cap_percent', t('Не больше, % от суммы счёта'), 'decimal'],
  ];
  const enforcementRows: [keyof typeof form, string][] = [
    ['bank_bik', t('БИК банка должника')],
    ['bank_address', t('Адрес банка')],
    ['bank_account', t('Счёт должника, 20 цифр')],
    ['fssp_office', t('Отделение приставов')],
    ['fssp_address', t('Адрес отделения')],
    ['ip_number', t('Номер исполнительного производства')],
    ['bailiff', t('Судебный пристав-исполнитель')],
    ['fns_office', t('Налоговая инспекция должника')],
  ];
  const showEnforcement = debtor.stage === 'enforcement' || Boolean(debtor.award);
  // Accounts found earlier (bank statements, FNS reply) are offered for the bank application.
  const accounts = (debtor.register ?? []).filter(
    (row) => row.kind === 'bank_account' && /^\d{20}$/.test(row.reference.replace(/\s/g, ''))
  );
  return (
    <form
      className="rc-details"
      onSubmit={(event) => {
        event.preventDefault();
        patch('/recovery/debtors/' + debtor.id + caseQuery(debtor), form)
          .then(() => {
            notify(t('Данные сохранены'));
            onSaved();
          })
          .catch((error) => notify(error.message, true));
      }}
    >
      {/^(\d{10}|\d{12})$/.test(debtor.inn || '') && (
        <button
          type="button"
          className="button button-outline rc-span"
          disabled={looking}
          onClick={fillByInn}
        >
          {looking ? t('Ищем…') : t('Заполнить по ИНН {0}', [debtor.inn])}
        </button>
      )}
      {rows.map(([key, label]) => (
        <label key={key}>
          {label}
          <input
            value={form[key] ?? ''}
            list={key === 'court_name' ? 'arbitration-courts' : undefined}
            onChange={(e) => {
              const value = e.target.value;
              const court = key === 'court_name' ? courts.find((row) => row.name === value) : null;
              setForm({
                ...form,
                [key]: value,
                ...(court ? { court_address: court.address } : {}),
              });
            }}
          />
        </label>
      ))}
      <datalist id="arbitration-courts">
        {courts.map((row) => (
          <option key={row.name} value={row.name} />
        ))}
      </datalist>
      {form.legal_address.trim() && (
        <button type="button" className="wf-text-button rc-span" onClick={courtByAddress}>
          {t('Определить суд по адресу должника')}
        </button>
      )}
      <h3 className="rc-span">{t('Неустойка по договору')}</h3>
      <p className="rc-muted rc-span">
        {t(
          'Если ставка указана, претензия, иск и расчёт считают неустойку вместо процентов по статье 395 ГК РФ. Частичные оплаты учитываются с даты поступления.'
        )}
      </p>
      {penaltyRows.map(([key, label, mode]) => (
        <label key={key}>
          {label}
          <input
            value={form[key] ?? ''}
            inputMode={mode as 'decimal' | undefined}
            placeholder={key === 'penalty_clause' ? t('например, п. 6.2 договора') : undefined}
            onChange={(e) => setForm({ ...form, [key]: e.target.value })}
          />
        </label>
      ))}
      {showEnforcement && (
        <>
          <h3 className="rc-span">{t('Кому направлять документы по листу')}</h3>
          {accounts.length > 0 && (
            <ul className="rc-account-pick rc-span" aria-label={t('Известные счета должника')}>
              {accounts.map((row) => {
                const number = row.reference.replace(/\s/g, '');
                const chosen = form.bank_account === number;
                return (
                  <li key={row.id}>
                    <span>
                      {row.title} · {number}
                    </span>
                    <button
                      type="button"
                      className="wf-text-button"
                      disabled={chosen}
                      onClick={() =>
                        setForm({
                          ...form,
                          bank_account: number,
                          bank_name: row.title || form.bank_name,
                          ...(row.title && row.title !== form.bank_name
                            ? { bank_bik: '', bank_address: '' }
                            : {}),
                        })
                      }
                    >
                      {chosen ? t('В заявлении') : t('Указать в заявлении в банк')}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          {enforcementRows.map(([key, label]) => (
            <label key={key}>
              {label}
              <input
                value={form[key] ?? ''}
                inputMode={['bank_bik', 'bank_account'].includes(key) ? 'numeric' : undefined}
                onChange={(e) => setForm({ ...form, [key]: e.target.value })}
              />
            </label>
          ))}
        </>
      )}
      <button className="button button-outline">{t('Сохранить')}</button>
    </form>
  );
}

/** The next court hearing: it joins the case deadlines, and the person responsible gets a reminder by mail. */
function HearingForm({
  debtor,
  notify,
  onSaved,
}: {
  debtor: DebtorDetail;
  notify: Notify;
  onSaved: () => void;
}) {
  const saved = {
    on: String(debtor.details.hearing_on ?? ''),
    time: String(debtor.details.hearing_time ?? ''),
    place: String(debtor.details.hearing_place ?? ''),
  };
  const [form, setForm] = useState(saved);
  function send(body: { on: string | null; time: string; place: string }, message: string) {
    post('/recovery/debtors/' + debtor.id + '/hearing' + caseQuery(debtor), body)
      .then(() => {
        notify(message);
        onSaved();
      })
      .catch((error) => notify(error.message, true));
  }
  return (
    <form
      className="rc-details"
      onSubmit={(event) => {
        event.preventDefault();
        send(form, t('Заседание сохранено'));
      }}
    >
      <label>
        {t('Дата заседания')}
        <input
          type="date"
          required
          min={today()}
          value={form.on}
          onChange={(e) => setForm({ ...form, on: e.target.value })}
        />
      </label>
      <label>
        {t('Время')}
        <input
          type="time"
          value={form.time}
          onChange={(e) => setForm({ ...form, time: e.target.value })}
        />
      </label>
      <label className="rc-span">
        {t('Зал, судья')}
        <input value={form.place} onChange={(e) => setForm({ ...form, place: e.target.value })} />
      </label>
      <p className="rc-muted rc-span">
        {t(
          'Накануне и в день заседания ответственному придёт письмо, без ответственного — руководителям.'
        )}
      </p>
      <div className="rc-action-buttons rc-span">
        <button className="button button-outline">{t('Сохранить')}</button>
        {saved.on && (
          <button
            type="button"
            className="wf-text-button"
            onClick={() => send({ on: null, time: '', place: '' }, t('Заседание снято'))}
          >
            {t('Снять заседание')}
          </button>
        )}
      </div>
    </form>
  );
}

function FinancingPanel({
  debtor,
  notify,
  onDone,
}: {
  debtor: DebtorDetail;
  notify: Notify;
  onDone: () => void;
}) {
  const [offer, setOffer] = useState<FinancingOffer | null>(null);
  const [amount, setAmount] = useState('');
  const [consent, setConsent] = useState(false);
  function submit(event: FormEvent) {
    event.preventDefault();
    post(`/financing/debtors/${debtor.id}/requests`, {
      product_id: offer!.id,
      amount: toKopeks(amount),
      consent,
    })
      .then(() => {
        notify(t('Заявка принята'));
        setOffer(null);
        onDone();
      })
      .catch((error) => notify(error.message, true));
  }
  return (
    <div className="rc-financing">
      <p className="rc-muted">
        {t(
          'Не ждите оплаты: получите часть денег сейчас. Решение принимает банк или финансовая компания, Mandato передаёт заявку с вашего согласия.'
        )}
      </p>
      {debtor.financing.has_active_request && (
        <p className="rc-note">{t('По этому должнику уже есть активная заявка.')}</p>
      )}
      <div className="rc-offers">
        {debtor.financing.items.map((item) => (
          <article key={item.id} className={item.eligible ? '' : 'is-off'}>
            <h3>{t(item.name)}</h3>
            <p>{t(item.summary)}</p>
            <dl>
              <div>
                <dt>{t('Предварительно')}</dt>
                <dd>
                  {money(item.amount_from, true)} – {money(item.amount_to, true)}
                </dd>
              </div>
              {item.annual_rate_percent && (
                <div>
                  <dt>{t('Ориентир ставки')}</dt>
                  <dd>{t('от {0}% годовых', [item.annual_rate_percent])}</dd>
                </div>
              )}
            </dl>
            {item.reasons.map((reason) => (
              <small key={reason}>{t(reason)}</small>
            ))}
            {item.eligible && (
              <button
                className="button button-outline"
                onClick={() => {
                  setOffer(item);
                  setAmount(String(Math.round(item.amount_to / 100)));
                  setConsent(false);
                }}
              >
                {t('Подать заявку')}
              </button>
            )}
          </article>
        ))}
      </div>
      {offer && (
        <form className="rc-action-form" onSubmit={submit}>
          <h3>{t(offer.name)}</h3>
          <label>
            {t('Сумма, ₽')}
            <input required value={amount} onChange={(e) => setAmount(e.target.value)} />
          </label>
          <label className="rc-check">
            <input
              type="checkbox"
              required
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
            />
            {t('Согласен передать данные о долге и документы финансовому партнёру')}
          </label>
          <small>
            {t(
              'Условия предварительные и не являются офертой. Окончательные условия определит партнёр.'
            )}
          </small>
          <div className="rc-action-buttons">
            <button className="button button-dark">{t('Отправить заявку')}</button>
            <button type="button" className="button button-outline" onClick={() => setOffer(null)}>
              {t('Отмена')}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function StepIcon({ state }: { state: string }) {
  if (state === 'done') return <CircleCheck size={18} aria-hidden="true" />;
  if (state === 'current') return <CircleDot size={18} aria-hidden="true" />;
  if (state === 'attention') return <CircleAlert size={18} aria-hidden="true" />;
  return <Circle size={18} aria-hidden="true" />;
}

export function DebtorCard({
  id,
  meta,
  isManager,
  onBack,
  onChanged,
  onOpenInvoice,
  onReply,
  notify,
}: {
  id: string;
  meta: Meta;
  isManager: boolean;
  onBack: () => void;
  onChanged: () => void;
  onOpenInvoice: (invoiceId: string) => void;
  onReply: (invoiceId: string) => void;
  notify: Notify;
}) {
  const [debtor, setDebtor] = useState<DebtorDetail | null>(null);
  const [tab, setTab] = useState<Tab>('overview');
  const [pending, setPending] = useState<string | null>(null);
  const [caseId, setCaseId] = useRouteField<string | null>('recoveryCase', null);
  const requestVersion = useRef(0);
  const [loadError, setLoadError] = useState('');
  const [mutating, setMutating] = useState(false);
  const load = useCallback(async () => {
    const version = ++requestVersion.current;
    setLoadError('');
    try {
      const result = await api<DebtorDetail>(
        `/recovery/debtors/${id}${caseId ? `?case_id=${encodeURIComponent(caseId)}` : ''}`
      );
      if (requestVersion.current === version) setDebtor(result);
    } catch (error) {
      if (requestVersion.current === version) {
        setDebtor(null);
        setLoadError((error as Error).message);
      }
    }
  }, [id, caseId]);
  useEffect(() => {
    setDebtor(null);
    setPending(null);
    void load();
    return () => {
      requestVersion.current++;
    };
  }, [load]);
  if (!debtor)
    return (
      <div className="rc-empty">
        {loadError ? (
          <>
            <p role="alert">{loadError}</p>
            <button
              className="button button-outline"
              onClick={() => {
                setCaseId(null);
                void load();
              }}
            >
              {t('К должнику')}
            </button>
          </>
        ) : (
          t('Загружаем…')
        )}
      </div>
    );
  async function run(action: string, values: Record<string, string> = {}) {
    if (mutating) return;
    setMutating(true);
    try {
      const body = Object.fromEntries(
        Object.entries(values)
          .filter(([, value]) => value !== '')
          .map(([key, value]) => [key, moneyFields.has(key) ? toKopeks(value) : value])
      );
      const result = await post<{ reminders_active?: boolean }>(
        `/recovery/debtors/${id}/actions${caseQuery(debtor)}`,
        {
          action,
          ...body,
        }
      );
      setPending(null);
      await load();
      onChanged();
      notify(
        action === 'start' && !result.reminders_active
          ? t('Должник в работе. Письма пойдут после подключения почты и утверждения правил.')
          : t('Готово')
      );
    } catch (error) {
      notify((error as Error).message, true);
    } finally {
      setMutating(false);
    }
  }
  const click = (action: string) =>
    meta.actions[action].required.length ? setPending(action) : void run(action);
  const primary = debtor.next_step?.action;
  const secondary = debtor.actions.filter(
    (action) => action !== primary && !['settle', 'write_off', 'withdraw'].includes(action)
  );
  const closing = debtor.actions.filter((action) =>
    ['settle', 'write_off', 'withdraw'].includes(action)
  );
  // After a court act the court checklist and route estimate no longer apply.
  const beforeCourtAct = !debtor.award && ['pretrial', 'court'].includes(debtor.stage);
  const canRun = (action: string) => isManager || !meta.actions[action].manager_only;
  const kinds = [
    ...Object.entries(meta.document_kinds).filter(([, kind]) => kind.stage === debtor.stage),
    ...debtor.custom_templates
      .filter((kind) => kind.stage === debtor.stage)
      .map((kind): [string, { title: string }] => [kind.kind, kind]),
  ];
  return (
    <div className="rc-page">
      <button className="wf-text-button rc-back" onClick={onBack}>
        <ArrowLeft size={14} />
        {t('Все должники')}
      </button>
      <header className="rc-head">
        <div>
          <h1>{debtor.name}</h1>
          <p>
            {debtor.inn ? t('ИНН {0}', [debtor.inn]) : t('ИНН не указан')} ·{' '}
            {debtor.read_only
              ? t('Все договоры и счета')
              : `${stageNames[debtor.stage]} · ${t(debtor.status_label)}`}
          </p>
        </div>
        <div className="rc-amount">
          <strong>{money(debtor.balance)}</strong>
          <small>{t('{0} дн. просрочки', [debtor.days_overdue])}</small>
          {debtor.award && debtor.award.left !== debtor.balance && (
            <small>{t('По судебному акту осталось {0}', [money(debtor.award.left)])}</small>
          )}
        </div>
      </header>

      <CaseScope
        disabled={mutating}
        key={debtor.selected_case_id ?? id}
        isManager={isManager}
        debtor={debtor}
        onSelect={(key) => {
          setPending(null);
          setCaseId(key);
        }}
        onCreated={() => {
          onChanged();
          void load();
        }}
        notify={notify}
      />
      {debtor.steps.length > 0 && !debtor.read_only && !debtor.legacy_review_required && (
        <ol className="rc-steps">
          {debtor.steps.map((step) => (
            <li key={step.key} className={`rc-step-${step.state}`}>
              <StepIcon state={step.state} />
              {t(step.label)}
            </li>
          ))}
        </ol>
      )}

      {debtor.next_step && !debtor.read_only && !debtor.legacy_review_required && (
        <section className="rc-next-card">
          <div>
            <small>{t('Следующий шаг')}</small>
            <p>{t(debtor.next_step.reason)}</p>
          </div>
          {debtor.next_step.document && meta.document_kinds[debtor.next_step.document] && (
            <button
              className="button button-dark"
              disabled={mutating}
              onClick={() =>
                post(`/recovery/debtors/${id}/documents${caseQuery(debtor)}`, {
                  kind: debtor.next_step!.document,
                })
                  .then(() => load())
                  .then(() => {
                    setTab('documents');
                    notify(t('Документ готов: скачайте его во вкладке «Документы»'));
                  })
                  .catch((error) => notify(error.message, true))
              }
            >
              {t('Сформировать: {0}', [t(meta.document_kinds[debtor.next_step.document].title)])}
            </button>
          )}
          {primary &&
            (canRun(primary) ? (
              <button
                className="button button-dark"
                disabled={mutating}
                onClick={() => click(primary)}
              >
                {t(meta.action_labels[primary])}
              </button>
            ) : (
              <small>{t('Решение принимает руководитель')}</small>
            ))}
        </section>
      )}
      {debtor.status === 'reminders' && !debtor.mail_connected && (
        <p className="rc-note">
          {t(
            'Почта не подключена, поэтому напоминания этому должнику пока не уходят. Подключить её можно в настройках, вкладка «Почта».'
          )}
        </p>
      )}
      {pending && (
        <ActionForm
          action={pending}
          meta={meta}
          defaultRoute={debtor.route || debtor.recommendation.route}
          onCancel={() => setPending(null)}
          onSubmit={(values) => run(pending, values)}
        />
      )}

      <nav className="rc-tabs" aria-label={t('Разделы карточки')}>
        {tabs
          .filter(([key]) => !debtor.read_only || ['overview', 'invoices', 'history'].includes(key))
          .map(([key, label]) => (
            <button key={key} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>
              {label}
            </button>
          ))}
      </nav>

      {tab === 'overview' && !debtor.read_only && !debtor.legacy_review_required && (
        <div className="rc-columns">
          {debtor.award && (
            <WritMoney
              debtor={debtor}
              isManager={isManager}
              notify={notify}
              onSaved={() => {
                void load();
                onChanged();
              }}
            />
          )}
          {beforeCourtAct && (
            <section className="rc-card">
              <h2>{t('Готовность к суду: {0}%', [debtor.evidence.score])}</h2>
              <ul className="rc-evidence">
                {debtor.evidence.items.map((item) => (
                  <li key={item.key} className={item.present ? 'is-done' : ''}>
                    <span className="rc-setup-mark">
                      {item.present ? <CircleCheck size={20} /> : <Circle size={20} />}
                    </span>
                    <div>
                      <strong>
                        {t(item.label)}
                        {!item.required && <em> · {t('желательно')}</em>}
                      </strong>
                      {!item.present && <small>{t(item.hint)}</small>}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section className="rc-card">
            <h2>{t('Оценка дела')}</h2>
            <dl className="rc-facts">
              <div>
                <dt>{t('Должник')}</dt>
                <dd>{t(debtor.solvency.label)}</dd>
              </div>
              {beforeCourtAct && (
                <div>
                  <dt>{t('Рекомендуемый маршрут')}</dt>
                  <dd>{routeNames[debtor.recommendation.route]}</dd>
                </div>
              )}
              {beforeCourtAct && debtor.economics && (
                <>
                  <div>
                    <dt>{t('Госпошлина')}</dt>
                    <dd>{money(debtor.economics.duty_amount, true)}</dd>
                  </div>
                  <div>
                    <dt>{t('Подготовка пакета')}</dt>
                    <dd>
                      {debtor.economics.package_included
                        ? debtor.economics.package_allowance === null
                          ? t('Входит в подписку')
                          : t('Входит в подписку, до {0} в месяц', [
                              debtor.economics.package_allowance,
                            ])
                        : money(debtor.economics.package_amount, true)}
                    </dd>
                  </div>
                </>
              )}
              {debtor.deadlines.map((item) => (
                <div key={item.key}>
                  <dt>{t(item.label)}</dt>
                  <dd>
                    {dateText(item.on)} · {t('{0} дн.', [item.days_left])}
                  </dd>
                </div>
              ))}
            </dl>
            {beforeCourtAct && <p className="rc-muted">{t(debtor.recommendation.reason)}</p>}
            {debtor.inn && (
              <button
                className="button button-outline"
                onClick={() =>
                  post('/integrations/registry/check', { inn: debtor.inn })
                    .then(() => load())
                    .then(() => notify(t('Проверка выполнена')))
                    .catch((error) => notify(error.message, true))
                }
              >
                {t('Проверить должника')}
              </button>
            )}
            {debtor.solvency.warning && <p className="rc-note">{t(debtor.solvency.warning)}</p>}
            {debtor.economics?.warnings.map((text) => (
              <p className="rc-note" key={text}>
                {t(text)}
              </p>
            ))}
          </section>
          {debtor.stage === 'court' && !debtor.read_only && (
            <section className="rc-card rc-span">
              <h2>{t('Ближайшее заседание')}</h2>
              <HearingForm
                key={String(debtor.details.hearing_on ?? '')}
                debtor={debtor}
                notify={notify}
                onSaved={() => void load()}
              />
            </section>
          )}
          <section className="rc-card rc-span">
            <h2>{t('Контакты')}</h2>
            <ContactsPanel debtorId={debtor.id} notify={notify} onChanged={() => void load()} />
          </section>
          <section className="rc-card rc-span">
            <h2>{t('Данные для документов')}</h2>
            <DetailsForm debtor={debtor} notify={notify} onSaved={() => void load()} />
          </section>
          {(secondary.length > 0 || closing.length > 0) && (
            <section className="rc-card rc-span">
              <h2>{t('Другие действия')}</h2>
              <div className="rc-action-list">
                {[...secondary, ...closing].filter(canRun).map((action) => (
                  <button
                    key={action}
                    disabled={mutating}
                    className="button button-outline"
                    onClick={() => setPending(action)}
                  >
                    {t(meta.action_labels[action])}
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      )}

      {tab === 'invoices' && (
        <div className="rc-table-wrap">
          <table className="rc-table">
            <thead>
              <tr>
                <th>{t('Счёт')}</th>
                <th>{t('Срок оплаты')}</th>
                <th className="rc-num">{t('Сумма')}</th>
                <th className="rc-num">{t('Остаток')}</th>
              </tr>
            </thead>
            <tbody>
              {debtor.invoices.map((item) => (
                <tr key={item.id}>
                  <td>
                    <button className="wf-text-button" onClick={() => onOpenInvoice(item.id)}>
                      {item.number}
                    </button>
                  </td>
                  <td>{dateText(item.due_on)}</td>
                  <td className="rc-num">{money(item.amount)}</td>
                  <td className="rc-num">{money(item.balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'conversation' && (
        <ConversationPanel
          debtor={debtor}
          notify={notify}
          onWrite={onOpenInvoice}
          onReply={onReply}
        />
      )}

      {tab === 'documents' && !debtor.read_only && !debtor.legacy_review_required && (
        <EvidencePanel
          key={debtor.selected_case_id ?? id}
          debtor={debtor}
          notify={notify}
          onSaved={() => void load()}
        />
      )}

      {tab === 'documents' && !debtor.read_only && !debtor.legacy_review_required && (
        <div className="rc-card">
          <div className="rc-card-head">
            <h2>{t('Претензии и заявления')}</h2>
            <a
              className="button button-outline"
              href={`/api/recovery/debtors/${id}/package${caseQuery(debtor)}`}
            >
              <Download size={14} />
              {t('Скачать пакет для суда')}
            </a>
          </div>
          <p className="rc-muted">
            {t(
              'В архиве: последние версии заявлений, файлы по долгу, действующие документы организации и опись с тем, что ещё проверить.'
            )}
          </p>
          {kinds.length > 0 && (
            <div className="rc-action-list">
              {kinds.map(([kind, item]) => (
                <button
                  key={kind}
                  className="button button-outline"
                  onClick={() =>
                    post(`/recovery/debtors/${id}/documents${caseQuery(debtor)}`, { kind })
                      .then(() => load())
                      .catch((error) => notify(error.message, true))
                  }
                >
                  {t(item.title)}
                </button>
              ))}
            </div>
          )}
          <ul className="rc-documents">
            {debtor.documents.map((doc) => (
              <li key={doc.id}>
                <span>
                  {t(doc.title)} · {t('версия {0}', [doc.version])}
                </span>
                <a href={`/api/recovery/documents/${doc.id}/download`}>
                  <Download size={14} />
                  DOCX
                </a>
              </li>
            ))}
            {(debtor.recognized ?? []).map((doc) => (
              <li key={doc.id}>
                <span>
                  {t(doc.title)} · {doc.filename}
                  <small>{t('Загружен через распознавание')}</small>
                </span>
                <a href={`/api/recovery/recognitions/${doc.id}/file`}>
                  <Download size={14} />
                  PDF
                </a>
              </li>
            ))}
            {debtor.documents.length === 0 && !debtor.recognized?.length && (
              <li className="rc-muted">{t('Документы появятся по мере движения дела.')}</li>
            )}
          </ul>
        </div>
      )}

      {tab === 'cases' && !debtor.read_only && !debtor.legacy_review_required && (
        <RegisterPanel
          key={debtor.selected_case_id ?? id}
          debtor={debtor}
          notify={notify}
          onSaved={() => void load()}
        />
      )}

      {tab === 'financing' && (
        <FinancingPanel debtor={debtor} notify={notify} onDone={() => void load()} />
      )}

      {tab === 'history' && (
        <ul className="rc-log rc-card">
          {debtor.log.length === 0 && <li className="rc-muted">{t('Действий пока нет.')}</li>}
          {debtor.log.map((row) => (
            <li key={row.id}>
              <strong>{t(meta.action_labels[row.action] ?? row.action)}</strong>
              <span>
                {dateText(row.created_at)} · {row.actor_name}
              </span>
              {row.detail && <small>{t(row.detail)}</small>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
