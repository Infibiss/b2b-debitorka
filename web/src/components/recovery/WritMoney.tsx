import { caseQuery } from './CaseScope';
import { useEffect, useState, type FormEvent } from 'react';
import { api, dateText, money, post, today, toKopeks } from '../../api';
import { t } from '../../i18n';
import type { DebtorDetail, Notify } from './types';

type BankRow = {
  id: string;
  paid_on: string;
  payer_name: string;
  reference: string;
  available_amount: number;
};

const sources: [string, string][] = [
  ['fssp', t('ФССП')],
  ['bank', t('Банк должника по листу')],
  ['debtor', t('Должник напрямую')],
];

/** Awarded, recovered and left under the court act, and receipts beyond the invoices. */
export function WritMoney({
  debtor,
  isManager,
  notify,
  onSaved,
}: {
  debtor: DebtorDetail;
  isManager: boolean;
  notify: Notify;
  onSaved: () => void;
}) {
  const award = debtor.award!;
  const [open, setOpen] = useState(false);
  const [bank, setBank] = useState<BankRow[]>([]);
  const [form, setForm] = useState({
    amount: '',
    paid_on: today(),
    source: 'fssp',
    reference: '',
    bank_payment_id: '',
  });
  const [busy, setBusy] = useState(false);
  const [undo, setUndo] = useState<{ id: string; reason: string } | null>(null);
  useEffect(() => {
    if (open)
      api<{ items: BankRow[] }>('/recovery/bank-payments/open')
        .then((result) => setBank(result.items))
        .catch(() => setBank([]));
  }, [open]);
  const closed = debtor.stage === 'closed';
  function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    post(`/recovery/debtors/${debtor.id}/writ-payments${caseQuery(debtor)}`, {
      amount: toKopeks(form.amount),
      paid_on: form.paid_on,
      source: form.source,
      reference: form.reference,
      ...(form.bank_payment_id ? { bank_payment_id: form.bank_payment_id } : {}),
    })
      .then(() => {
        notify(t('Поступление внесено'));
        setOpen(false);
        setForm({ ...form, amount: '', reference: '', bank_payment_id: '' });
        onSaved();
      })
      .catch((error) => notify(error.message, true))
      .finally(() => setBusy(false));
  }
  function reverse(event: FormEvent) {
    event.preventDefault();
    if (!undo) return;
    post(`/recovery/writ-payments/${undo.id}/reverse`, { reason: undo.reason })
      .then(() => {
        notify(t('Поступление отменено'));
        setUndo(null);
        onSaved();
      })
      .catch((error) => notify(error.message, true));
  }
  return (
    <section className="rc-card rc-span">
      <div className="rc-card-head">
        <h2>{t('Деньги по судебному акту')}</h2>
        {!closed && award.left > 0 && !open && (
          <button className="button button-outline" onClick={() => setOpen(true)}>
            {t('Поступление по листу')}
          </button>
        )}
      </div>
      <dl className="rc-award">
        <div>
          <dt>{t('Присуждено')}</dt>
          <dd>{money(award.total)}</dd>
        </div>
        <div>
          <dt>{t('Взыскано')}</dt>
          <dd>{money(award.recovered)}</dd>
        </div>
        <div className={award.left > 0 ? 'is-left' : 'is-done'}>
          <dt>{t('Осталось')}</dt>
          <dd>{money(award.left)}</dd>
        </div>
      </dl>
      {award.extra_paid > 0 && (
        <p className="rc-muted">
          {t('Из взысканного {0} — проценты и пошлина сверх счетов.', [money(award.extra_paid)])}
        </p>
      )}
      {open && (
        <form className="rc-action-form" onSubmit={submit}>
          <p className="rc-muted">
            {t(
              'Деньги сначала гасят счета, остаток — проценты и пошлину по судебному акту. Когда по акту ничего не останется, дело закроется само.'
            )}
          </p>
          <label>
            {t('Откуда пришли деньги')}
            <select
              value={form.source}
              onChange={(e) => setForm({ ...form, source: e.target.value })}
            >
              {sources.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {bank.length > 0 && (
            <label>
              {t('Строка банковской выписки')}
              <select
                value={form.bank_payment_id}
                onChange={(e) => {
                  const row = bank.find((item) => item.id === e.target.value);
                  setForm({
                    ...form,
                    bank_payment_id: e.target.value,
                    ...(row
                      ? {
                          paid_on: row.paid_on,
                          amount: String(Math.min(row.available_amount, award.left) / 100),
                          reference: form.reference || row.reference,
                        }
                      : {}),
                  });
                }}
              >
                <option value="">{t('Без выписки')}</option>
                {bank.map((row) => (
                  <option key={row.id} value={row.id}>
                    {dateText(row.paid_on)} · {row.payer_name || row.reference} ·{' '}
                    {money(row.available_amount)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            {t('Сумма, ₽')}
            <input
              required
              inputMode="decimal"
              value={form.amount}
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
            />
          </label>
          <label>
            {t('Дата поступления')}
            <input
              required
              type="date"
              disabled={Boolean(form.bank_payment_id)}
              value={form.paid_on}
              onChange={(e) => setForm({ ...form, paid_on: e.target.value })}
            />
          </label>
          <label>
            {t('Номер платёжного поручения')}
            <input
              required
              value={form.reference}
              onChange={(e) => setForm({ ...form, reference: e.target.value })}
            />
          </label>
          <div className="rc-action-buttons">
            <button className="button button-dark" disabled={busy}>
              {t('Внести')}
            </button>
            <button type="button" className="button button-outline" onClick={() => setOpen(false)}>
              {t('Отмена')}
            </button>
          </div>
        </form>
      )}
      {debtor.writ_payments.length > 0 && (
        <ul className="rc-documents">
          {debtor.writ_payments.map((row) => (
            <li key={row.id} className={row.reversed_at ? 'is-off' : ''}>
              <span>
                {dateText(row.paid_on)} · {t(row.source_label)} · {money(row.amount)} ·{' '}
                {row.reference}
                {row.reversed_at && <em> · {t('отменено')}</em>}
              </span>
              {isManager && !row.reversed_at && (
                <button
                  className="wf-text-button"
                  onClick={() => setUndo({ id: row.id, reason: '' })}
                >
                  {t('Отменить')}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {undo && (
        <form className="rc-action-form" onSubmit={reverse}>
          <label>
            {t('Почему отменяем')}
            <input
              required
              value={undo.reason}
              onChange={(e) => setUndo({ ...undo, reason: e.target.value })}
            />
          </label>
          <div className="rc-action-buttons">
            <button className="button button-dark">{t('Отменить поступление')}</button>
            <button type="button" className="button button-outline" onClick={() => setUndo(null)}>
              {t('Назад')}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
