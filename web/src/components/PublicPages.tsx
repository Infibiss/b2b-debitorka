import { useEffect, type ReactNode } from 'react';
import { ArrowRight, Check, FileText } from 'lucide-react';
import { publicText as t } from '../publicTypography';
import { openDemo } from './Landing';
import './public-pages.css';

export type PublicPageKind = 'product' | 'solutions' | 'integrations';

function Page({ title, lead, children }: { title: string; lead: string; children: ReactNode }) {
  useEffect(() => {
    // Anchors point below the hero; the prerendered page has no scroll position yet.
    if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, []);
  return (
    <div className="page">
      <header className="page-hero">
        <h1>{title}</h1>
        <p>{lead}</p>
        <div className="page-hero-actions">
          <button type="button" className="pill pill-dark" onClick={() => void openDemo()}>
            {t('Открыть демо-кабинет')}
            <ArrowRight aria-hidden="true" />
          </button>
          <a className="pill pill-ghost" href="/start?plan=trial">
            {t('Попробовать бесплатно')}
          </a>
        </div>
      </header>
      {children}
      <section className="page-final">
        <div>
          <h2>{t('Посмотрите сами')}</h2>
          <p>
            {t(
              'Демо-кабинет открывается без регистрации: семь вымышленных должников на всех этапах. Формируйте документы, двигайте дела, выгружайте отчёты — письма никому не уходят.'
            )}
          </p>
        </div>
        <button type="button" className="pill pill-dark" onClick={() => void openDemo()}>
          {t('Открыть демо-кабинет')}
          <ArrowRight aria-hidden="true" />
        </button>
      </section>
    </div>
  );
}

function Shot({
  name,
  alt,
}: {
  name: 'debtors' | 'case' | 'portfolio' | 'pretrial' | 'enforcement';
  alt: string;
}) {
  return (
    <figure className="page-shot">
      <picture>
        <source
          type="image/webp"
          srcSet={`/product/${name}-320.webp 320w, /product/${name}-720.webp 720w`}
          sizes="(max-width: 760px) 92vw, 46vw"
        />
        <img src={`/product/${name}.jpg`} alt={alt} loading="lazy" decoding="async" />
      </picture>
    </figure>
  );
}

function Steps({ items }: { items: [string, string][] }) {
  return (
    <ol className="page-steps">
      {items.map(([title, text], index) => (
        <li key={title}>
          <span className="page-step-number">{index + 1}</span>
          <strong>{title}</strong>
          <span>{text}</span>
        </li>
      ))}
    </ol>
  );
}

function Stage({
  id,
  eyebrow,
  title,
  lead,
  system,
  you,
  documents,
  shot,
}: {
  id: string;
  eyebrow: string;
  title: string;
  lead: string;
  system: string[];
  you: string[];
  documents?: string[];
  shot?: ReactNode;
}) {
  return (
    <section className="page-stage" id={id}>
      <div className="page-stage-head">
        <span className="page-eyebrow">{eyebrow}</span>
        <h2>{title}</h2>
        <p>{lead}</p>
      </div>
      {shot && <div className="page-stage-shot">{shot}</div>}
      <div className="page-stage-body">
        <div className="page-duty">
          <h3>{t('Делает Mandato')}</h3>
          <ul>
            {system.map((item) => (
              <li key={item}>
                <Check aria-hidden="true" />
                {item}
              </li>
            ))}
          </ul>
        </div>
        <div className="page-duty page-duty-you">
          <h3>{t('Решаете вы')}</h3>
          <ul>
            {you.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
        {documents && (
          <div className="page-docs">
            <h3>{t('Готовые документы')}</h3>
            <ul>
              {documents.map((item) => (
                <li key={item}>
                  <FileText aria-hidden="true" />
                  {item}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}

function Product() {
  return (
    <Page
      title={t('Весь путь долга')}
      lead={t(
        'От просроченного счёта до денег на расчётном счёте. Система ведёт дело по шагам и готовит документы, решения остаются за вами.'
      )}
    >
      <section className="page-section">
        <h2 className="page-section-title">{t('Как идёт дело')}</h2>
        <Steps
          items={[
            [t('Реестр'), t('Загрузите Excel или выгрузку из 1С. Колонки сервис найдёт сам.')],
            [
              t('До суда'),
              t('Напоминания по расписанию, претензия, разбор ответов и контроль обещаний.'),
            ],
            [
              t('Суд'),
              t('Приказ или иск по сумме и спору, пошлина, пакет документов одним архивом.'),
            ],
            [
              t('Исполнение'),
              t('Банк или пристав. Сервис ведёт деньги по листу до последнего рубля.'),
            ],
          ]}
        />
      </section>
      <Stage
        id="debtors"
        eyebrow={t('Шаг 1')}
        title={t('Реестр должников')}
        lead={t('Все долги в одном списке, у каждого виден следующий шаг.')}
        shot={
          <Shot
            name="debtors"
            alt={t(
              'Реестр должников Mandato с остатками, сроками просрочки и следующими действиями'
            )}
          />
        }
        system={[
          t(
            'Находит строку заголовков и смысл колонок, запоминает настройку для следующей загрузки'
          ),
          t('Собирает счета по должнику и договору, каждый договор — отдельное дело'),
          t('Подтягивает реквизиты и статус компании по ИНН'),
          t('Выгружает то, что на экране, в Excel или CSV'),
        ]}
        you={[
          t('Кого взыскивать, а кого поставить на паузу'),
          t('Кто из сотрудников ведёт должника'),
        ]}
      />
      <Stage
        id="pretrial"
        eyebrow={t('Шаг 2')}
        title={t('Досудебная работа')}
        lead={t('Письма уходят по вашим правилам, ответы разбирает система.')}
        shot={
          <Shot
            name="pretrial"
            alt={t(
              'Карточка должника Mandato: напоминания отправлены, должник обещал оплатить, готовность к суду'
            )}
          />
        }
        system={[
          t('Отправляет напоминания по расписанию с вашим текстом и порогом суммы'),
          t('Выбирает уровень претензии по сумме долга'),
          t('Считает проценты по ст. 395 ГК РФ по ставкам ЦБ'),
          t('Разбирает ответ должника: оплатит, спорит, просит рассрочку'),
          t('Следит за обещанием оплатить: нет денег в срок — предлагает следующий шаг'),
          t('Отсчитывает 30 дней ответа на претензию'),
        ]}
        you={[
          t('Тон и текст писем'),
          t('Что делать со спорным ответом'),
          t('Соглашаться ли на рассрочку'),
        ]}
        documents={[
          t('Уведомление о задолженности'),
          t('Претензия'),
          t('Последняя претензия'),
          t('Расчёт долга и процентов'),
          t('Соглашение о погашении'),
          t('Акт сверки'),
        ]}
      />
      <Stage
        id="court"
        eyebrow={t('Шаг 3')}
        title={t('Суд')}
        lead={t('Сервис выбирает приказ или иск и собирает пакет, который не вернут из-за мелочи.')}
        shot={
          <Shot
            name="case"
            alt={t('Карточка должника Mandato с тремя договорами и независимыми статусами')}
          />
        }
        system={[
          t('Выбирает приказ или иск по сумме и наличию спора'),
          t('Считает госпошлину и собирает реестр на оплату для бухгалтера'),
          t('Показывает, каких документов не хватает для суда'),
          t('Собирает пакет одним архивом: заявление, документы по долгу, доверенность, опись'),
          t('Распознаёт судебные акты и платёжки из PDF и переносит даты в дело'),
          t('Запоминает присуждённую сумму вместе с процентами и пошлиной'),
        ]}
        you={[t('Идти ли в суд'), t('Подписать и подать заявление через «Мой арбитр»')]}
        documents={[
          t('Заявление о выдаче судебного приказа'),
          t('Исковое заявление'),
          t('Иск после отмены приказа'),
          t('Уточнение требований'),
          t('Возврат и зачёт пошлины'),
        ]}
      />
      <Stage
        id="enforcement"
        eyebrow={t('Шаг 4')}
        title={t('Исполнение')}
        lead={t('Лист получен — дальше банк, налоговая или приставы.')}
        shot={
          <Shot
            name="enforcement"
            alt={t('Дело Mandato на исполнении: присуждено, взыскано и осталось по судебному акту')}
          />
        }
        system={[
          t('Считает срок предъявления листа с учётом времени исполнения'),
          t('Ведёт деньги по листу: присуждено, взыскано, осталось'),
          t('Напоминает, если денег нет два месяца, и готовит нужный документ'),
          t('Закрывает дело, когда получена вся сумма'),
        ]}
        you={[t('Куда предъявить лист: в банк должника или приставам')]}
        documents={[
          t('Заявление в банк'),
          t('Заявление в ФССП'),
          t('Запрос счетов в ФНС'),
          t('Ходатайство об аресте имущества'),
          t('Жалоба на бездействие пристава'),
          t('Отзыв листа'),
        ]}
      />
      <Stage
        id="analytics"
        eyebrow={t('Каждый день')}
        title={t('Картина по деньгам')}
        lead={t('Первый экран кабинета показывает, что происходит с дебиторкой.')}
        shot={
          <Shot
            name="portfolio"
            alt={t('Обзор портфеля Mandato с показателями задолженности, оплатами и графиками')}
          />
        }
        system={[
          t('Сумма в работе, просрочка, обещания и поступления за месяц'),
          t('Долг по срокам и этапам, поступления за 12 месяцев'),
          t('Сводный отчёт в Excel: присуждено, взыскано, осталось, чего не хватает'),
          t('Отчёты на почту по расписанию'),
          t('Журнал: кто что изменил и что выгрузил'),
        ]}
        you={[t('Какие графики держать на главной'), t('Кому и когда присылать отчёт')]}
      />
      <section className="page-section page-ai">
        <h2 className="page-section-title">{t('ИИ работает по правилам')}</h2>
        <div className="page-trio">
          <div>
            <strong>{t('Модель понимает текст')}</strong>
            <p>{t('Из ответа должника она выделяет намерение, обещанную дату и сумму.')}</p>
          </div>
          <div>
            <strong>{t('Код считает деньги')}</strong>
            <p>{t('Суммы, проценты, пошлины и сроки считают правила, а не модель.')}</p>
          </div>
          <div>
            <strong>{t('Спорное решает человек')}</strong>
            <p>{t('Если ответ неоднозначный или должник спорит, дело ждёт сотрудника.')}</p>
          </div>
        </div>
      </section>
    </Page>
  );
}

function Role({ title, who, rows }: { title: string; who: string; rows: [string, string][] }) {
  return (
    <section className="page-role">
      <div>
        <h2>{title}</h2>
        <p>{who}</p>
      </div>
      <dl>
        {rows.map(([task, answer]) => (
          <div key={task}>
            <dt>{task}</dt>
            <dd>{answer}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Solutions() {
  const yes = t('да');
  const no = '—';
  return (
    <Page
      title={t('Для всей команды')}
      lead={t(
        'Бухгалтер загружает, система ведёт, руководитель решает. Каждый видит свою работу, данные по долгу общие.'
      )}
    >
      <section className="page-section">
        <h2 className="page-section-title">{t('Как команда работает вместе')}</h2>
        <Steps
          items={[
            [t('Бухгалтер'), t('Загружает реестр долгов и выписку банка.')],
            [t('Mandato'), t('Отправляет письма, считает проценты, следит за сроками.')],
            [t('Руководитель'), t('Решает, идти ли в суд, и утверждает правила работы.')],
            [t('Юрист'), t('Проверяет пакет и подаёт его в суд.')],
            [t('Бухгалтер'), t('Вносит поступления. Дело закрывается само.')],
          ]}
        />
      </section>
      <Role
        title={t('Руководителю')}
        who={t('Владелец бизнеса или финансовый директор')}
        rows={[
          [
            t('Сколько денег зависло и где'),
            t('Главная: сумма в работе, просрочка, обещания, поступления'),
          ],
          [t('Не потерять долг'), t('У каждого должника виден следующий шаг и срок')],
          [t('Решать, а не делать'), t('Суд, мандат ИИ и реквизиты — только с вашего согласия')],
          [t('Отчёт для собственника'), t('Сводный Excel и письмо по расписанию')],
        ]}
      />
      <Role
        title={t('Бухгалтеру')}
        who={t('Тот, кто ведёт счета и оплаты')}
        rows={[
          [t('Загрузить долги'), t('Excel или выгрузка из 1С, колонки находятся сами')],
          [t('Сверить оплаты'), t('Выписка банка сопоставляется со счетами')],
          [t('Частичная оплата'), t('Долг уменьшается сам, дело видит остаток')],
          [t('Оплатить пошлины'), t('Реестр пошлин одним файлом')],
        ]}
      />
      <Role
        title={t('Юристу')}
        who={t('Свой юрист или внешний')}
        rows={[
          [t('Собрать документы'), t('Договор, УПД и переписка уже в карточке дела')],
          [t('Подготовить заявление'), t('Готовый DOCX по вашему шаблону, суммы прописью')],
          [t('Не пропустить срок'), t('Претензионный срок, давность и срок листа считаются сами')],
          [t('Подать в суд'), t('Пакет одним архивом с описью')],
        ]}
      />
      <section className="page-section">
        <h2 className="page-section-title">{t('Кто что может')}</h2>
        <div className="page-table-wrap">
          <table className="page-table">
            <thead>
              <tr>
                <th scope="col">{t('Действие')}</th>
                <th scope="col">{t('Руководитель')}</th>
                <th scope="col">{t('Бухгалтер')}</th>
                <th scope="col">{t('Наблюдатель')}</th>
              </tr>
            </thead>
            <tbody>
              {(
                [
                  [t('Смотреть дела, документы и отчёты'), yes, yes, yes],
                  [t('Загружать реестр, вносить оплаты, формировать документы'), yes, yes, no],
                  [t('Передать дело в суд, задать правила и реквизиты'), yes, no, no],
                  [t('Приглашать сотрудников и менять роли'), yes, no, no],
                  [t('Журнал действий'), yes, no, yes],
                ] as const
              ).map(([action, ...cells]) => (
                <tr key={action}>
                  <th scope="row">{action}</th>
                  {cells.map((cell, index) => (
                    <td key={index}>{cell}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="page-note">
          {t(
            'Наблюдатель — для собственника, аудитора или внешнего юриста: всё видит, ничего не меняет. Права проверяет сервер, а каждое действие попадает в журнал.'
          )}
        </p>
      </section>
    </Page>
  );
}

type Status = 'ready' | 'setup' | 'documents';

function Connection({ name, text, status }: { name: string; text: string; status: Status }) {
  const label = {
    ready: t('Работает сразу'),
    setup: t('Настраиваем вместе'),
    documents: t('Готовим документы'),
  }[status];
  return (
    <li className="page-connection">
      <span className={`page-badge page-badge-${status}`}>{label}</span>
      <strong>{name}</strong>
      <span>{text}</span>
    </li>
  );
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="page-group">
      <h2>{title}</h2>
      <ul>{children}</ul>
    </section>
  );
}

function Integrations() {
  return (
    <Page
      title={t('Подключения')}
      lead={t(
        'Mandato работает с тем, что у вас уже есть: Excel, 1С, банк и почта. Ничего не нужно переносить вручную.'
      )}
    >
      <div className="page-legend">
        <span className="page-badge page-badge-ready">{t('Работает сразу')}</span>
        <span>{t('без настройки')}</span>
        <span className="page-badge page-badge-setup">{t('Настраиваем вместе')}</span>
        <span>{t('нужны ваш доступ или ключ')}</span>
        <span className="page-badge page-badge-documents">{t('Готовим документы')}</span>
        <span>{t('подаёте вы')}</span>
      </div>
      <Group title={t('Долги')}>
        <Connection
          name={t('Excel и CSV')}
          status="ready"
          text={t('Любой реестр: сервис найдёт строку заголовков и колонки, запомнит настройку.')}
        />
        <Connection
          name={t('1С')}
          status="setup"
          text={t('Счета и контрагенты из 1С по OData. Без доступа подойдёт выгрузка в Excel.')}
        />
        <Connection
          name={t('ОСВ по 62 счёту и акты сверки')}
          status="ready"
          text={t('Остатки по контрагентам для сверки с реестром.')}
        />
      </Group>
      <Group title={t('Деньги')}>
        <Connection
          name={t('Выписка банка')}
          status="ready"
          text={t('Файл в формате 1С из любого банка. Оплаты сопоставляются со счетами.')}
        />
        <Connection
          name={t('Т-Банк')}
          status="setup"
          text={t('Выписка по API, без выгрузки файлов.')}
        />
      </Group>
      <Group title={t('Должник и переписка')}>
        <Connection
          name={t('Ваша корпоративная почта')}
          status="setup"
          text={t('Письма уходят с вашего адреса, ответы должников собираются в кабинет.')}
        />
        <Connection
          name={t('Диадок')}
          status="setup"
          text={t('Входящие документы из электронного документооборота.')}
        />
      </Group>
      <Group title={t('Проверки и расчёты')}>
        <Connection
          name={t('Реквизиты по ИНН')}
          status="ready"
          text={t('Название, адрес, ОГРН и статус компании: ликвидация, банкротство.')}
        />
        <Connection
          name={t('Ставки Банка России')}
          status="ready"
          text={t('Ключевая ставка для процентов по ст. 395 ГК РФ.')}
        />
        <Connection
          name={t('YandexGPT')}
          status="ready"
          text={t('Разбор ответов должников. Данные остаются в России.')}
        />
        <Connection
          name={t('Своя модель в контуре')}
          status="setup"
          text={t('Для банков: локальная модель без выхода в интернет.')}
        />
      </Group>
      <Group title={t('Суд и исполнение')}>
        <Connection
          name={t('«Мой арбитр»')}
          status="documents"
          text={t('Заявление и пакет документов, готовые к загрузке.')}
        />
        <Connection
          name={t('ФССП и банки')}
          status="documents"
          text={t('Заявления о возбуждении производства и о списании по листу.')}
        />
        <Connection name={t('ФНС')} status="documents" text={t('Запрос о счетах должника.')} />
      </Group>
      <Group title={t('Выгрузки')}>
        <Connection
          name={t('Excel, CSV, DOCX, ZIP')}
          status="ready"
          text={t('Отчёты, документы в Word и пакет для суда одним архивом.')}
        />
      </Group>
    </Page>
  );
}

export function PublicPages({ kind }: { kind: PublicPageKind }) {
  if (kind === 'product') return <Product />;
  if (kind === 'solutions') return <Solutions />;
  return <Integrations />;
}
