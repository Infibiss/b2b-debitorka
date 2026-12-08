import { expect, test } from './fixtures';

const password = 'Correct-horse-24!';

async function signUp(page: import('@playwright/test').Page) {
  const email = `owner-${Date.now()}-${Math.random().toString(16).slice(2)}@example.ru`;
  await page.goto('/app?mode=register');
  await page.getByLabel('Ваше имя').fill('Анна');
  await page.getByLabel('Компания', { exact: true }).fill('ООО Поставка');
  await page.getByLabel('ИНН компании', { exact: true }).fill('7701234567');
  await page.getByLabel('Рабочая почта').fill(email);
  await page.getByLabel('Пароль', { exact: true }).fill(password);
  for (const box of await page.getByRole('checkbox').all()) await box.check();
  await page.locator('form').getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByRole('heading', { name: 'Главная' })).toBeVisible();
}

async function addInvoice(page: import('@playwright/test').Page) {
  const csrf = await page.evaluate(
    async () => (await (await fetch('/api/auth/me')).json()).csrf_token
  );
  const day = (offset: number) =>
    new Date(Date.now() + offset * 86400000).toISOString().slice(0, 10);
  const response = await page.request.post('/api/invoices', {
    headers: { 'X-CSRF-Token': csrf },
    data: {
      company: 'ООО Север',
      inn: '7701234567',
      email: 'ap@example.ru',
      number: 'СЧ-1',
      issued_on: day(-40),
      due_on: day(-20),
      amount: 50000000,
      notes: '',
    },
  });
  expect(response.ok()).toBeTruthy();
}

test('new client sees setup steps and moves a debtor to work', async ({ page }) => {
  await signUp(page);
  await expect(page.getByText('Настройка: 0 из 6')).toBeVisible();
  await addInvoice(page);
  await page.goto('/app?section=debtors');
  await page.getByRole('button', { name: 'ООО Север' }).click();
  await expect(page.getByRole('heading', { name: 'ООО Север' })).toBeVisible();
  await expect(page.getByText('Готовность к суду: 0%')).toBeVisible();
  await page.getByRole('button', { name: 'Начать работу' }).click();
  await expect(page.getByText('Напоминания').first()).toBeVisible();
  await page.getByRole('button', { name: 'Финансирование' }).last().click();
  await expect(page.getByRole('heading', { name: 'Факторинг' })).toBeVisible();
});

test('debtor card holds documents, correspondence and invoice actions', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await expect(page.getByText('Инструменты')).toHaveCount(0);
  await page.goto('/app?section=debtors');
  await page.getByRole('button', { name: 'ООО Север' }).click();
  await page.getByRole('button', { name: 'Документы', exact: true }).click();
  await page.getByLabel('Номер и название').fill('Договор № 12 от 01.02.2026');
  await page.getByRole('button', { name: 'Добавить документ' }).click();
  await expect(page.getByText(/Договор № 12 от 01.02.2026/).first()).toBeVisible();
  await page.getByRole('button', { name: 'Обзор', exact: true }).click();
  await expect(page.getByText('Готовность к суду: 25%')).toBeVisible();
  await page.getByRole('button', { name: 'Переписка', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Переписка и события' })).toBeVisible();
  await page.getByRole('button', { name: 'Написать должнику' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
});

test('a contract penalty set on the card goes into the calculation', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await page.goto('/app?section=debtors');
  await page.getByRole('button', { name: 'ООО Север' }).click();
  const details = page.locator('.rc-card').filter({ hasText: 'Данные для документов' });
  await details.getByLabel('Неустойка, % в день').fill('0,1');
  await details.getByLabel('Пункт договора о неустойке').fill('п. 6.2 договора');
  await details.getByRole('button', { name: 'Сохранить' }).click();
  await expect(page.getByText('Данные сохранены')).toBeVisible();
  await page.goto('/app?section=templates');
  await page
    .getByRole('navigation', { name: 'Шаблоны' })
    .getByRole('button', { name: 'Расчёт задолженности и процентов' })
    .click();
  const editor = page.locator('.rc-template-editor');
  await editor.getByRole('button', { name: 'Показать документ' }).click();
  await expect(editor.getByLabel('Документ с данными должника')).toContainText(
    'неустойка по договору'
  );
});

test('a known debtor account goes into the bank application in one click', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  const csrf = await page.evaluate(
    async () => (await (await fetch('/api/auth/me')).json()).csrf_token
  );
  const headers = { 'X-CSRF-Token': csrf };
  const debtor = (await (await page.request.get('/api/recovery/debtors')).json()).items[0].id;
  const day = new Date(Date.now() - 5 * 86400000).toISOString().slice(0, 10);
  const writ = await page.request.post(`/api/recovery/debtors/${debtor}/actions`, {
    headers,
    data: {
      action: 'writ_in_hand',
      reference: 'ФС 012345678',
      writ_on: day,
      act_on: day,
      case_number: 'А40-1/2026',
      award_amount: 50000000,
    },
  });
  expect(writ.ok()).toBeTruthy();
  const account = await page.request.post(`/api/recovery/debtors/${debtor}/register`, {
    headers,
    data: {
      kind: 'bank_account',
      on_date: day,
      title: 'ПАО Сбербанк',
      reference: '40702810900000000001',
      status: '',
      note: '',
    },
  });
  expect(account.ok()).toBeTruthy();
  await page.goto('/app?section=debtors&stage=enforcement');
  await page.getByRole('button', { name: 'ООО Север' }).first().click();
  const details = page.locator('.rc-card').filter({ hasText: 'Данные для документов' });
  await details.getByRole('button', { name: 'Указать в заявлении в банк' }).click();
  await expect(details.getByLabel('Счёт должника, 20 цифр')).toHaveValue('40702810900000000001');
  await expect(details.getByLabel('Банк должника', { exact: true })).toHaveValue('ПАО Сбербанк');
  await expect(details.getByRole('button', { name: 'В заявлении' })).toBeDisabled();
});

test('a debtor keeps several contacts and letters go to the chosen email', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await page.goto('/app?section=debtors');
  await page.getByRole('button', { name: 'ООО Север' }).click();
  const card = page
    .locator('.rc-card')
    .filter({ has: page.getByRole('heading', { name: 'Контакты', exact: true }) });
  const list = card.getByLabel('Контакты должника');
  await expect(list).toContainText('ap@example.ru');
  await card.getByRole('button', { name: 'Добавить контакт' }).click();
  await card.getByLabel('Адрес почты').fill('director@example.ru');
  await card.getByLabel('Роль').fill('Директор');
  await card.getByRole('button', { name: 'Добавить', exact: true }).click();
  const director = list.locator('li').filter({ hasText: 'director@example.ru' });
  await director.getByRole('button', { name: 'Писать сюда' }).click();
  await expect(director).toContainText('Для писем');
  await card.getByRole('button', { name: 'Добавить контакт' }).click();
  await card.getByLabel('Тип').selectOption('phone');
  await card.getByLabel('Номер телефона').fill('8 912 345-67-89');
  await card.getByRole('button', { name: 'Добавить', exact: true }).click();
  await expect(list).toContainText('+79123456789');
  await director.getByRole('button', { name: 'Не актуален' }).click();
  await expect(card).toContainText('Адрес для писем не выбран');
});

test('the court follows the debtor address', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await page.goto('/app?section=debtors');
  await page.getByRole('button', { name: 'ООО Север' }).click();
  const details = page.locator('.rc-card').filter({ hasText: 'Данные для документов' });
  await details.getByLabel('Юридический адрес должника').fill('167000, Респ Коми, г Сыктывкар');
  await details.getByRole('button', { name: 'Определить суд по адресу должника' }).click();
  await expect(details.getByLabel('Арбитражный суд')).toHaveValue(
    'Арбитражный суд Республики Коми'
  );
  await expect(details.getByLabel('Адрес суда')).not.toHaveValue('');
});

test('provider details and a separate consent are published', async ({ page }) => {
  await page.goto('/company');
  await expect(page.getByText('326265100166493').first()).toBeVisible();
  await page.goto('/consent');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Согласие на обработку персональных данных' })
  ).toBeVisible();
  await page.goto('/app?mode=register');
  await expect(page.getByRole('checkbox')).toHaveCount(2);
  await expect(
    page.getByRole('link', { name: 'согласие на обработку персональных данных' })
  ).toHaveAttribute('href', '/consent');
});

test('the site and workspace switch to English', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Понятно' }).click();
  await page.getByRole('button', { name: 'Switch to English' }).click();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await expect(page.getByRole('link', { name: 'Try for free' }).first()).toBeVisible();
  await signUpInEnglish(page);
});

async function signUpInEnglish(page: import('@playwright/test').Page) {
  await page.goto('/app?mode=register&lang=en');
  await page.getByLabel('Your name').fill('Anna');
  await page.getByLabel('Company', { exact: true }).fill('Supply LLC');
  await page.getByLabel('Company INN', { exact: true }).fill('7701234567');
  await page.getByLabel('Work email').fill(`en-${Date.now()}@example.ru`);
  await page.getByLabel('Password', { exact: true }).fill(password);
  for (const box of await page.getByRole('checkbox').all()) await box.check();
  await page.locator('form').getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('heading', { name: 'Home' })).toBeVisible();
}
