import { locale, t } from '../i18n';
import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api, post } from '../api';
import { OperationForm, DeskError, value } from './OperationsUI';
import { SupportContact } from './AccountHelp';
type Setup = {
  connected: boolean;
  can_request: boolean;
  request: null | {
    id: string;
    email: string;
    status: string;
    note: string;
    owner?: string;
    verified_at?: string;
    verification_reference?: string;
  };
};
export function MailSetup({ onLoaded }: { onLoaded?: () => void }) {
  const [setup, setSetup] = useState<Setup | null>(null),
    [error, setError] = useState(''),
    [checking, setChecking] = useState(false),
    [checkedAt, setCheckedAt] = useState('');
  const load = () =>
    api<Setup>('/mail/setup')
      .then(setSetup)
      .catch((e) => setError((e as Error).message));
  function recheck() {
    setChecking(true);
    void load().finally(() => {
      setChecking(false);
      setCheckedAt(new Date().toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' }));
    });
  }
  useEffect(() => {
    void load().finally(() => onLoaded?.());
  }, [onLoaded]);
  return (
    <section className="ops-card mail-setup">
      <div className="mail-setup-heading">
        <h2>{t('Подключение почты')}</h2>
        <div className="mail-setup-state">
          {checkedAt && (
            <span className="mail-setup-checked" role="status">
              {t('Проверено в {0}', [checkedAt])}
            </span>
          )}
          {setup && (
            <span
              className={`mail-setup-badge ${setup.connected && setup.request?.verified_at ? 'is-success' : 'is-warning'}`}
            >
              {setup.connected
                ? setup.request?.verified_at
                  ? t('Подключена')
                  : t('Нужна проверка')
                : t('Не подключена')}
            </span>
          )}
          <button
            type="button"
            className="icon-button"
            aria-label={t('Проверить статус подключения')}
            title={t('Проверить статус подключения')}
            disabled={checking}
            onClick={recheck}
          >
            <RefreshCw size={16} className={checking ? 'wf-spinning' : ''} />
          </button>
        </div>
      </div>
      <DeskError>{error}</DeskError>
      {!setup ? (
        <p>{t('Проверяем подключение…')}</p>
      ) : setup.connected ? (
        <p
          className={`mail-setup-status ${setup.request?.verified_at ? 'is-success' : 'is-warning'}`}
          role="status"
        >
          {setup.request?.verified_at
            ? t('Контрольное письмо доставлено. Можно включать отправку по вашим правилам.')
            : t('Настройки сохранены. Администратору нужно проверить доставку письма.')}
        </p>
      ) : (
        <>
          <p className="mail-setup-status is-warning">
            {t(
              'Письма пока можно готовить и скачивать. Чтобы отправлять их из Mandato, оставьте заявку на подключение.'
            )}
          </p>
          {setup.request && (
            <div className="mail-setup-request" role="status">
              <strong>
                {t('Заявка №')} {setup.request.id.slice(0, 8)} ·{' '}
                {(
                  {
                    pending: t('Ожидает администратора'),
                    in_progress: t('В работе'),
                    completed: t('Обработана'),
                  } as Record<string, string>
                )[setup.request.status] || setup.request.status}
              </strong>
              <p>
                {t('Адрес:')} {setup.request.email}
              </p>
              {setup.request.owner && (
                <p>
                  {t('Ответственный:')} {setup.request.owner}
                </p>
              )}
              {setup.request.note && <p>{setup.request.note}</p>}
            </div>
          )}
          {setup.can_request ? (
            <OperationForm
              draftKey="mail-setup"
              label={setup.request ? t('Обновить заявку') : t('Оставить заявку на подключение')}
              submit={async (data) => {
                setSetup(await post<Setup>('/mail/setup', { email: value(data, 'email') }));
              }}
              onDone={() => {}}
            >
              <label className="field full-width">
                {t('Почта для отправки писем покупателям')}
                <input
                  type="email"
                  name="email"
                  defaultValue={setup.request?.email || ''}
                  required
                />
              </label>
            </OperationForm>
          ) : (
            <p>{t('Попросите руководителя оставить заявку в этом разделе.')}</p>
          )}
        </>
      )}
      <SupportContact question={t('Вопрос по подключению почты?')} />
    </section>
  );
}
