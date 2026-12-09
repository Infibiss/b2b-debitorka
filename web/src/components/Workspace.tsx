import { t } from '../i18n';
import { ContextHelp } from './ContextHelp';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  LayoutDashboard,
  Files,
  Mail,
  Settings as SettingsIcon,
  Check,
  RefreshCw,
  X,
  Wallet,
  AlertCircle,
  TrendingUp,
  Scale,
  ClipboardCheck,
  ScanText,
} from 'lucide-react';
import { Brand } from './Brand';
import { WorkspaceProfile } from './WorkspaceProfile';
import { Auth } from './Auth';
import { useInvitationToken } from './useInvitationToken';
import { InboxStatus, TeamSettings, roleName } from './TeamSettings';
import { OrgDocuments } from './recovery/OrgDocuments';
import { CreateInvoice, ImportInvoices } from './InvoiceForms';
import { DebtDrawer } from './DebtDrawer';
import { FinanceDesk } from './FinanceDesk';
import { AgentDesk } from './AgentDesk';
import { ConnectionsDesk } from './ConnectionsDesk';
import {
  api,
  post,
  patch,
  setCsrf,
  type Session,
  type Invoice,
  type Settings,
  ApiError,
} from '../api';
import './workspace.css';
import { navigate, useRouteField, WorkContext } from '../navigation';
import { clearFormDrafts, hasFormDrafts, useFormDraft } from './useFormDraft';
import { MailSetup } from './MailSetup';
import WorkspaceDataSettings from './WorkspaceDataSettings';
import { LanguageChoice } from './LanguageSwitch';
import { RecoveryHome } from './recovery/RecoveryHome';
import { DebtorsDesk, type View } from './recovery/DebtorsDesk';
import { DebtorCard } from './recovery/DebtorCard';
import { RecognizeDesk } from './recovery/RecognizeDesk';
import { OrganizationDialog, OrganizationMenu } from './recovery/Organizations';
import {
  AutomationForm,
  FinancingDesk,
  OrganizationForm,
  ReportsDesk,
  TemplatesDesk,
} from './recovery/RecoverySettings';
import type { Meta } from './recovery/types';
import './recovery/recovery.css';
import './polish.css';
type Tab =
  | 'home'
  | 'debtors'
  | 'finance'
  | 'financing'
  | 'recognize'
  | 'templates'
  | 'reports'
  | 'settings'
  | 'agent';
type SettingsTab = 'organization' | 'automation' | 'connections' | 'team' | 'mail';
const navigation = [
  { id: 'home' as Tab, label: t('Главная'), icon: LayoutDashboard },
  { id: 'debtors' as Tab, label: t('Должники'), icon: Scale },
  { id: 'agent' as Tab, label: t('Ответы должников'), icon: Mail },
  { id: 'finance' as Tab, label: t('Оплаты'), icon: Wallet },
  { id: 'financing' as Tab, label: t('Финансирование'), icon: TrendingUp },
  { id: 'recognize' as Tab, label: t('Распознавание'), icon: ScanText },
  { id: 'templates' as Tab, label: t('Шаблоны'), icon: Files },
  { id: 'reports' as Tab, label: t('Отчёты'), icon: ClipboardCheck },
  { id: 'settings' as Tab, label: t('Настройки'), icon: SettingsIcon },
];
const settingsTabs: [SettingsTab, string][] = [
  ['organization', t('Компания')],
  ['automation', t('Автоматизация')],
  ['connections', t('Подключения')],
  ['team', t('Команда')],
  ['mail', t('Почта')],
];
export function Workspace() {
  const invitation = useInvitationToken();
  const [routeTab, setTab] = useRouteField<Tab>('section', 'home');
  const tab = navigation.some((item) => item.id === routeTab) ? routeTab : 'home';
  const [debtorId] = useRouteField<string | null>('debtor', null);
  const [stage] = useRouteField<View>('stage', 'pretrial');
  const [settingsTab] = useRouteField<SettingsTab>('settingsTab', 'organization');
  const [meta, setMeta] = useState<Meta | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [selected, setSelected] = useRouteField<string | null>('invoice', null);
  const [contextInvoice] = useRouteField<string>('context', '');
  const [contextCase] = useRouteField<string>('case', '');
  const [helpOpen, setHelpOpen] = useState(false);
  const [addingOrganization, setAddingOrganization] = useState(false);
  const [intent] = useRouteField<string>('intent', '');
  const [session, setSession] = useState<Session | null>(null),
    [checking, setChecking] = useState(true),
    [loadError, setLoadError] = useState(''),
    [invoices, setInvoices] = useState<Invoice[]>([]),
    [settings, setSettings] = useState<Settings | null>(null),
    [modal, setModal] = useState<'create' | 'import' | null>(null),
    [toast, setToast] = useState<{ text: string; error: boolean } | null>(null),
    [refreshing, setRefreshing] = useState(false);
  useEffect(() => {
    if (!session || !intent) return;
    if (intent === 'import') setModal('import');
    if (intent === 'service') {
      setHelpOpen(true);
    }
    navigate({ intent: null }, true);
  }, [session, intent]);
  const notify = useCallback((text: string, error = false) => setToast({ text, error }), []);
  useEffect(() => {
    if (!toast) return;
    const timeout = setTimeout(() => setToast(null), 6000);
    return () => clearTimeout(timeout);
  }, [toast]);
  const acceptSession = useCallback((s: Session) => {
    setCsrf(s.csrf_token);
    setSession(s);
  }, []);
  const checkSession = useCallback(async () => {
    setChecking(true);
    try {
      acceptSession(await api<Session>('/auth/me'));
      setLoadError('');
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setSession(null);
      else setLoadError((e as Error).message);
    } finally {
      setChecking(false);
    }
  }, [acceptSession]);
  useEffect(() => {
    void checkSession();
  }, [checkSession]);
  const [confirmNotice, setConfirmNotice] = useState<{ text: string; error: boolean } | null>(null);
  useEffect(() => {
    const token = new URLSearchParams(location.hash.slice(1)).get('confirm');
    if (!token) return;
    history.replaceState(null, '', location.pathname + location.search);
    post<{ detail: string }>('/auth/confirm-email', { token })
      .then((result) => {
        setConfirmNotice({ text: result.detail, error: false });
        void checkSession();
      })
      .catch((e) => setConfirmNotice({ text: (e as Error).message, error: true }));
  }, [checkSession]);
  useEffect(() => {
    if (!session || !confirmNotice) return;
    setToast(confirmNotice);
    setConfirmNotice(null);
  }, [session, confirmNotice]);
  async function resendConfirmation() {
    try {
      notify((await post<{ detail: string }>('/auth/confirm-email/send')).detail);
    } catch (e) {
      notify((e as Error).message, true);
    }
  }
  const refresh = useCallback(async () => {
    if (!session) return;
    setRefreshing(true);
    try {
      const [list, config] = await Promise.all([
        api<{ items: Invoice[] }>('/invoices'),
        api<Settings>('/settings'),
      ]);
      setInvoices(list.items);
      setSettings(config);
      setMeta(await api<Meta>('/recovery/meta'));
      setRefreshKey((value) => value + 1);
      setLoadError('');
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        setSession(null);
        setCsrf('');
      } else setLoadError((e as Error).message);
    } finally {
      setRefreshing(false);
    }
  }, [session]);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  async function logout() {
    if (
      hasFormDrafts() &&
      !window.confirm(t('В этой вкладке есть черновики. При выходе они будут удалены. Выйти?'))
    )
      return;
    try {
      await post('/auth/logout');
      clearFormDrafts();
      setSession(null);
      setCsrf('');
      setInvoices([]);
      navigate({
        section: null,
        mode: 'login',
        invoice: null,
        case: null,
        caseTab: null,
        context: null,
        legal: null,
        legalTab: null,
        financeTab: null,
        source: null,
        documentsTab: null,
        auditInvoice: null,
        factsStep: null,
        party: null,
        returnTo: null,
        agentProposal: null,
        proposal: null,
        sourceAgent: null,
        workSearch: null,
        workQueue: null,
        workView: null,
      });
    } catch (e) {
      notify((e as Error).message, true);
    }
  }
  if (checking)
    return (
      <div className="loading">
        <div className="spinner" />
        {t('Открываем рабочее пространство…')}
      </div>
    );
  if (!session || invitation || new URLSearchParams(location.hash.slice(1)).has('reset'))
    return loadError ? (
      <div className="loading">
        <p>{loadError}</p>
        <button className="button button-dark" onClick={() => void checkSession()}>
          {t('Повторить')}
        </button>
      </div>
    ) : (
      <Auth onSession={acceptSession} />
    );
  const done = (message?: string, warning = false) => {
    setModal(null);
    void refresh();
    notify(message ?? (modal === 'import' ? t('Реестр загружен') : t('Счёт добавлен')), warning);
  };
  function goTo(target: string) {
    const [where, filter] = target.split('|');
    const [section, detail] = where.split(':');
    if (section === 'debtors' && detail === 'import') {
      navigate({ section: 'debtors', stage: null, debtor: null });
      setModal('import');
    } else if (section === 'debtors')
      navigate({ section, stage: detail || null, debtor: null, filter: filter || null });
    else navigate({ section, settingsTab: detail || null, debtor: null });
  }
  return (
    <WorkContext.Provider
      value={{ userId: session.user.id, invoiceId: contextInvoice, caseId: contextCase }}
    >
      <div className="workspace">
        <a className="skip-link" href="#workspace-main">
          {t('К содержимому')}
        </a>
        <aside className="sidebar">
          <div className="sidebar-brand">
            <Brand />
            <button
              className={`icon-button sidebar-refresh ${refreshing ? 'refreshing' : ''}`}
              onClick={() => void refresh()}
              aria-label={t('Обновить данные')}
              title={loadError ? t('Нет связи') : t('Обновить данные')}
              disabled={refreshing}
            >
              <RefreshCw size={15} />
            </button>
          </div>
          <nav className="workspace-nav" aria-label={t('Разделы кабинета')}>
            {navigation.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => {
                  navigate({ section: id, debtor: null });
                }}
                data-tour={`nav-${id}`}
                className={tab === id ? 'active' : ''}
                aria-current={tab === id ? 'page' : undefined}
              >
                <Icon size={17} />
                <span>{label}</span>
                {tab === id && <i />}
              </button>
            ))}
          </nav>
          <div className="sidebar-bottom">
            <WorkspaceProfile
              name={session.user.name}
              company={settings?.company || session.user.company}
              role={roleName(session.user.role)}
              organizations={
                <OrganizationMenu notify={notify} onAdd={() => setAddingOrganization(true)} />
              }
              onLogout={() => void logout()}
            />
          </div>
        </aside>
        <div className="workspace-body">
          <main id="workspace-main" className="workspace-main" data-tour="workspace">
            {session.user.confirmation_available && !session.user.email_confirmed && (
              <p className="viewer-note confirm-note" role="note">
                {t('Подтвердите почту {0}: ссылка пришла в письме после регистрации.', [
                  session.user.email,
                ])}
                <button type="button" onClick={() => void resendConfirmation()}>
                  {t('Отправить ещё раз')}
                </button>
              </p>
            )}
            {session.user.demo_until && (
              <p className="viewer-note demo-note" role="note">
                {t(
                  'Демо-кабинет: компании и суммы вымышленные, письма никому не уходят. Пробуйте всё: формируйте документы, двигайте дела, выгружайте отчёты.'
                )}
                <button
                  type="button"
                  onClick={() =>
                    void post('/auth/logout')
                      .catch(() => undefined)
                      .finally(() => (location.href = '/start'))
                  }
                >
                  {t('Создать свой кабинет')}
                </button>
              </p>
            )}
            {session.user.role === 'viewer' && (
              <p className="viewer-note" role="note">
                {t('Режим просмотра: вы видите дела, документы и отчёты, но ничего не меняете.')}
              </p>
            )}
            {loadError && (
              <div className="page-error" role="alert">
                <AlertCircle size={16} />
                {loadError}
                <button onClick={() => void refresh()}>{t('Повторить')}</button>
              </div>
            )}
            {debtorId && meta ? (
              <DebtorCard
                key={debtorId}
                id={debtorId}
                meta={meta}
                isManager={session.user.role === 'manager'}
                onBack={() => navigate({ debtor: null, recoveryCase: null })}
                onChanged={() => void refresh()}
                onOpenInvoice={setSelected}
                onReply={(id) => navigate({ debtor: null, section: 'agent', context: id })}
                notify={notify}
              />
            ) : tab === 'home' ? (
              <RecoveryHome
                onOpenDebtor={(id, caseId) =>
                  navigate({ debtor: id, recoveryCase: caseId ?? null })
                }
                onGo={goTo}
                onImport={() => setModal('import')}
                refreshKey={refreshKey}
                notify={notify}
              />
            ) : tab === 'debtors' ? (
              <DebtorsDesk
                initialStage={stage}
                meta={meta}
                isManager={session.user.role === 'manager'}
                onOpen={(id, caseId) => navigate({ debtor: id, recoveryCase: caseId ?? null })}
                onImport={() => setModal('import')}
                onCreate={() => setModal('create')}
                refreshKey={refreshKey}
                notify={notify}
              />
            ) : tab === 'financing' ? (
              <FinancingDesk notify={notify} isManager={session.user.role === 'manager'} />
            ) : tab === 'recognize' ? (
              <RecognizeDesk notify={notify} onChanged={() => void refresh()} />
            ) : tab === 'templates' && meta ? (
              <TemplatesDesk meta={meta} notify={notify} />
            ) : tab === 'reports' ? (
              <ReportsDesk notify={notify} />
            ) : tab === 'settings' && settingsTab !== 'mail' ? (
              <div className="rc-page">
                <header className="rc-head">
                  <h1>{t('Настройки')}</h1>
                  <LanguageChoice />
                </header>
                <SettingsNav current={settingsTab} />
                {settingsTab === 'organization' ? (
                  <>
                    <OrganizationForm notify={notify} onSaved={() => void refresh()} />
                    <OrgDocuments notify={notify} canEdit={session.user.role === 'manager'} />
                  </>
                ) : settingsTab === 'automation' ? (
                  <AutomationForm notify={notify} onSaved={() => void refresh()} />
                ) : settingsTab === 'connections' ? (
                  <ConnectionsDesk
                    invoices={invoices}
                    onChanged={() => void refresh()}
                    notify={notify}
                    onNavigate={(next) => setTab(next)}
                  />
                ) : (
                  <TeamSettings notify={notify} />
                )}
              </div>
            ) : tab === 'finance' ? (
              <FinanceDesk
                key={contextInvoice}
                invoices={invoices}
                onChanged={() => void refresh()}
                notify={notify}
              />
            ) : tab === 'agent' ? (
              <AgentDesk
                key={contextInvoice}
                invoices={invoices}
                onChanged={() => void refresh()}
                notify={notify}
              />
            ) : settings ? (
              <div className="rc-page">
                <header className="rc-head">
                  <h1>{t('Настройки')}</h1>
                  <LanguageChoice />
                </header>
                <SettingsNav current="mail" />
                <SettingsPanel
                  settings={settings}
                  notify={notify}
                  onSave={async (data) => {
                    await patch('/settings', data);
                    await refresh();
                    notify(t('Настройки сохранены'));
                  }}
                />
              </div>
            ) : (
              <div className="loading">
                <div className="spinner" />
                {t('Загружаем настройки…')}
              </div>
            )}
          </main>
        </div>
        {helpOpen && <ContextHelp onClose={() => setHelpOpen(false)} />}
        {addingOrganization && (
          <OrganizationDialog notify={notify} onClose={() => setAddingOrganization(false)} />
        )}
        {modal === 'create' && <CreateInvoice onClose={() => setModal(null)} onDone={done} />}{' '}
        {modal === 'import' && <ImportInvoices onClose={() => setModal(null)} onDone={done} />}{' '}
        {selected && (
          <DebtDrawer
            id={selected}
            onClose={() => setSelected(null)}
            onChange={() => void refresh()}
            notify={notify}
          />
        )}{' '}
        {toast && (
          <div
            className={`toast ${toast.error ? 'error-toast' : ''}`}
            role={toast.error ? 'alert' : 'status'}
          >
            {toast.error ? <AlertCircle size={16} /> : <Check size={16} />}
            <span>{toast.text}</span>
            <button
              className="toast-close"
              aria-label={t('Закрыть уведомление')}
              onClick={() => setToast(null)}
            >
              <X size={14} />
            </button>
          </div>
        )}
      </div>
    </WorkContext.Provider>
  );
}
function SettingsPanel({
  settings,
  onSave,
  notify,
}: {
  settings: Settings;
  onSave: (s: Partial<Settings>) => Promise<void>;
  notify: (text: string, error?: boolean) => void;
}) {
  const draft = useFormDraft('settings');
  const [mailLoaded, setMailLoaded] = useState(false);
  const onMailLoaded = useCallback(() => setMailLoaded(true), []);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [changed, setChanged] = useState<string[]>([]);
  // Each card shows its own save button once one of its fields differs from what is saved.
  function track(form: HTMLFormElement | null) {
    if (!form) return;
    const cards = [...form.querySelectorAll<HTMLElement>('[data-card]')];
    setChanged(
      cards
        .filter((card) =>
          [
            ...card.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea'),
          ].some((field) => field.value !== field.defaultValue)
        )
        .map((card) => card.dataset.card ?? '')
    );
  }
  useEffect(() => {
    // A restored draft differs from the saved values from the start.
    const timer = window.setTimeout(() => track(draft.ref.current), 0);
    return () => window.clearTimeout(timer);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  function saveBar(card: string) {
    if (!changed.includes(card)) return null;
    return (
      <div className="settings-card-save">
        <span>{t('Есть несохранённые изменения')}</span>
        <button type="submit" className="button button-dark" disabled={busy}>
          {busy ? t('Сохраняем…') : t('Сохранить')}
          <Check size={17} />
        </button>
      </div>
    );
  }
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    setError('');
    setBusy(true);
    const f = Object.fromEntries(new FormData(e.currentTarget));
    try {
      await onSave({
        ...f,
        annual_rate: Number(f.annual_rate),
        cooldown_days: Number(f.cooldown_days),
      });
      draft.clear();
      // What is saved becomes the new baseline, so the save buttons go away.
      form
        .querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input, textarea')
        .forEach((field) => {
          field.defaultValue = field.value;
        });
      setChanged([]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <form
        ref={draft.ref}
        className="settings-form"
        onSubmit={save}
        onInput={(e) => track(e.currentTarget)}
      >
        {draft.status && (
          <p className="draft-status" role="status">
            {draft.status}
          </p>
        )}
        <section className="settings-panel" data-card="company">
          <div className="settings-intro">
            <h2>{t('Компания и письма')}</h2>
            <p>{t('Эти данные подставляются в письма должникам.')}</p>
          </div>
          <div className="form-grid">
            <label className="field full-width">
              {t('Название компании')}
              <input required name="company" defaultValue={settings.company} maxLength={160} />
            </label>
            <label className="field">
              {t('Имя отправителя')}
              <input
                required
                name="sender_name"
                defaultValue={settings.sender_name}
                maxLength={100}
              />
            </label>
            <label className="field">
              {t('Почта для ответа')}
              <input type="email" name="reply_to" defaultValue={settings.reply_to} />
            </label>
            <label className="field full-width">
              {t('Реквизиты для оплаты')}
              <textarea
                rows={4}
                name="bank_details"
                defaultValue={settings.bank_details}
                maxLength={2000}
                placeholder={t('Расчётный счёт, банк, БИК')}
              />
            </label>
          </div>
          {saveBar('company')}
        </section>
        <section className="settings-panel" data-card="rules">
          <div className="settings-intro">
            <h2>{t('Правила работы')}</h2>
            <p>{t('Ограничения действуют при подготовке и отправке писем.')}</p>
          </div>
          <div className="form-grid">
            <label className="field">
              {t('Пауза между письмами, дней')}
              <input
                type="number"
                required
                min={1}
                max={30}
                name="cooldown_days"
                defaultValue={settings.cooldown_days}
              />
            </label>
            <label className="field">
              {t('Ставка по кредиту, % годовых')}
              <input
                type="number"
                required
                min={0}
                max={100}
                step="0.1"
                name="annual_rate"
                defaultValue={settings.annual_rate}
              />
            </label>
            <p className="form-note full-width">
              {t(
                'Повторное напоминание не уйдёт раньше указанного срока. Оплаченные, спорные и поставленные на паузу счета исключаются из отправки.'
              )}
            </p>
          </div>
          {saveBar('rules')}
        </section>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </form>
      <MailSetup onLoaded={onMailLoaded} />
      <InboxStatus notify={notify} />
      <WorkspaceDataSettings layoutReady={mailLoaded} />
    </>
  );
}

function SettingsNav({ current }: { current: SettingsTab }) {
  return (
    <nav className="rc-tabs rc-settings-tabs" aria-label={t('Разделы настроек')}>
      {settingsTabs.map(([key, label]) => (
        <button
          key={key}
          className={current === key ? 'active' : ''}
          aria-current={current === key ? 'page' : undefined}
          onClick={() => navigate({ section: 'settings', settingsTab: key })}
        >
          {label}
        </button>
      ))}
    </nav>
  );
}
