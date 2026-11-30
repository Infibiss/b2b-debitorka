import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { api, del, post, put } from '../../api';
import { t } from '../../i18n';
import { stageNames } from './RecoveryHome';
import type { Notify, Stage } from './types';

type Column = { key: string; label: string };
type Member = { id: string; name: string };
type Schedule = {
  id: string;
  name: string;
  columns: string[];
  weekdays: number[];
  month_day: number | null;
  hour: number;
  stage: string;
  min_days: number;
  recipients: string[];
  active: boolean;
  last_sent_on: string | null;
  last_status: string;
};
const days = [t('Пн'), t('Вт'), t('Ср'), t('Чт'), t('Пт'), t('Сб'), t('Вс')];
const blank = {
  id: '',
  name: '',
  stage: '',
  minDays: '0',
  active: true,
  weekdays: [4] as number[],
  monthDay: '',
  hour: '15',
  columns: ['name', 'inn', 'stage', 'status', 'balance', 'days'],
  recipients: [] as string[],
};

export function ReportSchedules({ notify }: { notify: Notify }) {
  const [items, setItems] = useState<Schedule[]>([]);
  const [mailReady, setMailReady] = useState(true);
  const [columns, setColumns] = useState<Column[]>([]);
  const [team, setTeam] = useState<Member[]>([]);
  const [form, setForm] = useState<typeof blank | null>(null);
  const load = useCallback(
    () =>
      api<{ items: Schedule[]; mail_ready: boolean }>('/recovery/report-schedules')
        .then((result) => {
          setItems(result.items);
          setMailReady(result.mail_ready);
        })
        .catch((error) => notify(error.message, true)),
    [notify]
  );
  useEffect(() => {
    void load();
    api<{ items: Column[] }>('/recovery/report/columns').then((result) => setColumns(result.items));
    api<{ members: Member[] }>('/workflow/team').then((result) => setTeam(result.members));
  }, [load]);
  const toggle = <T,>(list: T[], value: T) =>
    list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
  const body = (data: typeof blank) => ({
    name: data.name,
    stage: data.stage,
    min_days: Number(data.minDays) || 0,
    weekdays: data.weekdays,
    month_day: data.monthDay ? Number(data.monthDay) : null,
    hour: Number(data.hour),
    columns: data.columns,
    recipients: data.recipients,
    active: data.active,
  });
  const asForm = (row: Schedule): typeof blank => ({
    id: row.id,
    name: row.name,
    stage: row.stage,
    minDays: String(row.min_days),
    active: row.active,
    weekdays: row.weekdays,
    monthDay: row.month_day ? String(row.month_day) : '',
    hour: String(row.hour),
    columns: row.columns,
    recipients: row.recipients,
  });
  function save(data: typeof blank, message: string) {
    const request = data.id
      ? put(`/recovery/report-schedules/${data.id}`, body(data))
      : post('/recovery/report-schedules', body(data));
    return request
      .then(() => {
        setForm(null);
        notify(message);
        return load();
      })
      .catch((error) => notify(error.message, true));
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    void save(form!, t('Расписание сохранено'));
  }
  function remove(row: Schedule) {
    if (!window.confirm(t('Удалить расписание «{0}»?', [row.name]))) return;
    void del(`/recovery/report-schedules/${row.id}`)
      .then(load)
      .catch((error) => notify(error.message, true));
  }
  return (
    <section className="rc-card">
      <div className="rc-card-head">
        <h2>{t('Отчёты по расписанию')}</h2>
        {!form && (
          <button
            className="button button-outline"
            disabled={team.length === 0}
            onClick={() => setForm({ ...blank, recipients: team.slice(0, 1).map((m) => m.id) })}
          >
            {t('Новое расписание')}
          </button>
        )}
      </div>
      {!mailReady && (
        <p className="rc-note">{t('Почта сервиса пока не настроена: отчёты не будут уходить.')}</p>
      )}
      <ul className="rc-documents">
        {items.map((row) => (
          <li key={row.id}>
            <span>
              <strong>{row.name}</strong>
              {!row.active && <em className="rc-paused">{t('на паузе')}</em>} ·{' '}
              {row.weekdays.map((day) => days[day]).join(', ')}
              {row.month_day ? ` · ${t('{0} число', [row.month_day])}` : ''} · {row.hour}:00
              {row.stage ? ` · ${stageNames[row.stage as Stage]}` : ''}
              {row.min_days ? ` · ${t('просрочка от {0} дн.', [row.min_days])}` : ''}
              {row.last_status && <small>{`${row.last_sent_on}: ${t(row.last_status)}`}</small>}
            </span>
            <span className="rc-row-actions">
              <button className="wf-text-button" onClick={() => setForm(asForm(row))}>
                {t('Изменить')}
              </button>
              <button
                className="wf-text-button"
                onClick={() =>
                  void save(
                    { ...asForm(row), active: !row.active },
                    row.active ? t('Расписание на паузе') : t('Расписание включено')
                  )
                }
              >
                {row.active ? t('Пауза') : t('Включить')}
              </button>
              <button className="wf-text-button" onClick={() => remove(row)}>
                {t('Удалить')}
              </button>
            </span>
          </li>
        ))}
      </ul>
      {form && (
        <form className="rc-settings" onSubmit={submit}>
          <div className="rc-grid">
            <label>
              {t('Название')}
              <input
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </label>
            <label>
              {t('Час отправки')}
              <input
                type="number"
                min={0}
                max={23}
                value={form.hour}
                onChange={(e) => setForm({ ...form, hour: e.target.value })}
              />
            </label>
            <label>
              {t('Этап')}
              <select
                value={form.stage}
                onChange={(e) => setForm({ ...form, stage: e.target.value })}
              >
                <option value="">{t('Все этапы')}</option>
                {(Object.keys(stageNames) as Stage[]).map((key) => (
                  <option key={key} value={key}>
                    {stageNames[key]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t('Просрочка от, дней')}
              <input
                type="number"
                min={0}
                max={3650}
                value={form.minDays}
                onChange={(e) => setForm({ ...form, minDays: e.target.value })}
              />
            </label>
            <label>
              {t('Число месяца (необязательно)')}
              <input
                type="number"
                min={1}
                max={28}
                value={form.monthDay}
                onChange={(e) => setForm({ ...form, monthDay: e.target.value })}
              />
            </label>
          </div>
          <div className="rc-weekdays">
            {days.map((label, index) => (
              <label key={label} className="rc-check">
                <input
                  type="checkbox"
                  checked={form.weekdays.includes(index)}
                  onChange={() => setForm({ ...form, weekdays: toggle(form.weekdays, index) })}
                />
                {label}
              </label>
            ))}
          </div>
          <h3>{t('Кому')}</h3>
          <div className="rc-report-columns">
            {team.map((member) => (
              <label key={member.id} className="rc-check">
                <input
                  type="checkbox"
                  checked={form.recipients.includes(member.id)}
                  onChange={() =>
                    setForm({ ...form, recipients: toggle(form.recipients, member.id) })
                  }
                />
                {member.name}
              </label>
            ))}
          </div>
          <h3>{t('Колонки')}</h3>
          <div className="rc-report-columns">
            {columns.map((column) => (
              <label key={column.key} className="rc-check">
                <input
                  type="checkbox"
                  checked={form.columns.includes(column.key)}
                  onChange={() => setForm({ ...form, columns: toggle(form.columns, column.key) })}
                />
                {t(column.label)}
              </label>
            ))}
          </div>
          <div className="rc-action-buttons">
            <button className="button button-dark">{t('Сохранить')}</button>
            <button type="button" className="button button-outline" onClick={() => setForm(null)}>
              {t('Отмена')}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
