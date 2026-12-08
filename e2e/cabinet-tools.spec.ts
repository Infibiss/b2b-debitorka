import { expect, test, navigate, type Page } from './fixtures';

const password = 'Correct-horse-24!';

async function signUp(page: Page) {
  const email = `tools-${Date.now()}-${Math.random().toString(16).slice(2)}@example.ru`;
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

async function addInvoice(page: Page) {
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

test('a court order pdf becomes a proposal tied to the debtor', async ({ page, browser }) => {
  const printer = await (await browser.newContext()).newPage();
  await printer.setContent(
    '<meta charset="utf-8"><pre>АРБИТРАЖНЫЙ СУД ГОРОДА МОСКВЫ\nСУДЕБНЫЙ ПРИКАЗ\n12 марта 2026 года Дело № А40-777/2026\nВзыскать с ООО Север (ИНН 7701234567) задолженность 500 000 руб.</pre>'
  );
  const buffer = await printer.pdf();
  await signUp(page);
  await addInvoice(page);
  await page.reload();
  await navigate(page, 'Распознавание');
  await page.getByLabel('Загрузить PDF').setInputFiles({
    name: 'order.pdf',
    mimeType: 'application/pdf',
    buffer,
  });
  const card = page.locator('.rc-recognition');
  await expect(card.getByRole('heading', { name: 'Судебный приказ' })).toBeVisible();
  await expect(card.getByLabel('Номер дела')).toHaveValue('А40-777/2026');
  await expect(card.getByLabel('Должник').locator('option:checked')).toHaveText('ООО Север');
  await card.getByRole('button', { name: 'Подтвердить' }).click();
  await expect(page.locator('.rc-recognition')).toHaveCount(0);
});

test('a second company has its own debtors and can be switched back', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await page.reload();
  const profile = page.getByRole('button', { name: 'Профиль и настройки' });
  await profile.click();
  await page.getByRole('menuitem', { name: 'Добавить организацию' }).click();
  const dialog = page.getByRole('dialog', { name: 'Новая организация' });
  await dialog.getByLabel('Название').fill('ООО Вторая');
  await dialog.getByRole('button', { name: 'Создать' }).click();
  await profile.click();
  await expect(page.getByRole('menuitemradio', { name: 'ООО Вторая' })).toHaveAttribute(
    'aria-checked',
    'true'
  );
  await page.keyboard.press('Escape');
  await navigate(page, 'Должники');
  await expect(page.getByRole('button', { name: 'ООО Север' })).toHaveCount(0);
  await profile.click();
  await page.getByRole('menuitemradio', { name: 'ООО Поставка' }).click();
  await expect(page.getByRole('heading', { name: 'Главная' })).toBeVisible();
  await navigate(page, 'Должники');
  await expect(page.getByRole('button', { name: 'ООО Север' }).first()).toBeVisible();
});

test('home charts change type, gain a chart and a report gets a schedule', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await page.reload();
  const charts = page.getByRole('region', { name: 'Графики' });
  await expect(charts.getByRole('heading', { name: 'Долг по сроку просрочки' })).toBeVisible();
  await page.getByRole('button', { name: 'Настроить графики' }).click();
  const first = charts.locator('.ch-card').first();
  await first.getByLabel('Вид').selectOption('line');
  await expect(first.locator('.ch-line')).toBeVisible();
  await charts.getByRole('button', { name: 'Добавить график' }).click();
  const added = charts.locator('.ch-card').last();
  await added.getByLabel('Вид').selectOption('number');
  // Saves are queued in order; the last one carries the final layout.
  const saved = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/recovery/home') &&
      response.request().method() === 'PUT' &&
      (response.request().postData() || '').includes('"overdue"')
  );
  await added.getByLabel('Что считать').selectOption('overdue');
  await saved;
  await expect(added.locator('.ch-number')).toContainText('500');
  await page.getByRole('button', { name: 'Готово' }).click();
  await page.reload();
  await expect(charts.locator('.ch-card').first().locator('.ch-line')).toBeVisible();
  await expect(charts.locator('.ch-card')).toHaveCount(5);
  await navigate(page, 'Отчёты');
  await page.getByRole('button', { name: 'Новое расписание' }).click();
  await page.locator('.rc-settings').getByLabel('Название').fill('Для бухгалтерии');
  await page.locator('.rc-settings').getByRole('button', { name: 'Сохранить' }).click();
  await expect(page.locator('.rc-documents')).toContainText('Для бухгалтерии');
});

test('an own report is kept under a name and opens again', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await navigate(page, 'Отчёты');
  const builder = page.locator('.rc-card').filter({ hasText: 'Свой отчёт' });
  await builder.getByLabel('Просрочка от, дней').fill('30');
  await builder.getByLabel('Название отчёта').fill('Больше месяца');
  await builder.getByRole('button', { name: 'Сохранить отчёт' }).click();
  const saved = builder.getByLabel('Сохранённые отчёты');
  await expect(saved).toContainText('Больше месяца');
  await expect(saved).toContainText('от 30 дн.');
  await page.reload();
  await builder.getByLabel('Просрочка от, дней').fill('0');
  await saved.getByRole('button', { name: 'Открыть' }).click();
  await expect(builder.getByLabel('Просрочка от, дней')).toHaveValue('30');
  await expect(builder.getByRole('button', { name: 'Сохранить изменения' })).toBeVisible();
  page.once('dialog', (dialog) => dialog.accept());
  await saved.getByRole('button', { name: 'Удалить отчёт «Больше месяца»' }).click();
  await expect(builder.getByLabel('Сохранённые отчёты')).toHaveCount(0);
});

test('a click on a home chart opens the debtor list with that filter', async ({ page }) => {
  await signUp(page);
  await addInvoice(page);
  await page.reload();
  const charts = page.getByRole('region', { name: 'Графики' });
  const stages = charts.locator('.ch-card').filter({ hasText: 'Долг по этапам' });
  await stages.getByRole('button', { name: /Досудебная работа/ }).click();
  await expect(page).toHaveURL(/section=debtors/);
  await expect(page).toHaveURL(/stage=pretrial/);
  await expect(page.getByRole('button', { name: 'ООО Север' }).first()).toBeVisible();
  await page.goto('/app?section=home');
  const statuses = charts.locator('.ch-card').filter({ hasText: 'Должники по статусам' });
  await statuses.locator('.ch-bar-link').first().click();
  await expect(page).toHaveURL(/filter=status/);
  await expect(page.getByLabel('Фильтр по статусу')).not.toHaveValue('');
  await expect(page.getByRole('button', { name: 'ООО Север' }).first()).toBeVisible();
  // The limitation filter keeps a fresh debt and hides it once only expired ones are asked for.
  await page.getByLabel('Срок давности').selectOption('expired');
  await expect(page.getByRole('button', { name: 'ООО Север' })).toHaveCount(0);
});

test('a template is tried on a debtor, own documents are edited, unsaved text is kept', async ({
  page,
}) => {
  await signUp(page);
  await addInvoice(page);
  await navigate(page, 'Шаблоны');
  const editor = page.locator('.rc-template-editor');
  const text = editor.getByLabel('Текст шаблона');
  await expect(text).not.toHaveValue('');
  await text.fill('Долг {{principal}} руб., дело {{case_number}}');
  await expect(editor).toContainText('Есть несохранённые изменения');
  await editor.getByRole('button', { name: 'Показать документ' }).click();
  const preview = editor.getByLabel('Документ с данными должника');
  await expect(preview).toContainText('Пусто у этого должника: Номер дела');
  await expect(preview).not.toContainText('{{');
  // Leaving with unsaved text asks first; declining keeps the text.
  page.once('dialog', (dialog) => dialog.dismiss());
  await page.getByRole('navigation', { name: 'Шаблоны' }).getByRole('button').nth(1).click();
  await expect(text).toHaveValue('Долг {{principal}} руб., дело {{case_number}}');
  page.once('dialog', (dialog) => dialog.dismiss());
  await navigate(page, 'Главная');
  await expect(page.getByRole('heading', { name: 'Шаблоны документов' })).toBeVisible();

  const own = page.locator('.rc-card').filter({ hasText: 'Мои документы' });
  await own.getByRole('button', { name: 'Новый документ' }).click();
  await own.getByLabel('Название').fill('Письмо директору');
  await own.getByLabel('Заголовок документа').fill('ПИСЬМО');
  await own.getByLabel('Текст', { exact: true }).fill('Уважаемый {{debtor.name}}');
  await own.getByRole('button', { name: 'Показать документ' }).click();
  await expect(own.getByLabel('Документ с данными должника')).toContainText('Уважаемый ООО Север');
  await own.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect(own.locator('.rc-documents')).toContainText('Письмо директору');
  await own.getByRole('button', { name: 'Изменить' }).click();
  await expect(own.getByLabel('Название')).toHaveValue('Письмо директору');
  await own.getByLabel('Название').fill('Письмо собственнику');
  await own.getByRole('button', { name: 'Сохранить изменения' }).click();
  await expect(own.locator('.rc-documents')).toContainText('Письмо собственнику');
  await expect(own.locator('.rc-documents li')).toHaveCount(1);
});

test('a case in court offers the next hearing form', async ({ page }) => {
  await page.goto('/');
  expect((await page.request.post('/api/demo')).ok()).toBeTruthy();
  await page.goto('/app?section=debtors&stage=court');
  await page.locator('.rc-table button, .rc-debtor-name').first().click();
  const form = page.locator('.rc-card').filter({ hasText: 'Ближайшее заседание' });
  await expect(form.getByLabel('Дата заседания')).toBeVisible();
  await expect(form.getByLabel('Зал, судья')).toBeVisible();
});

test('the workspace fits every width without sideways scrolling', async ({ page }) => {
  test.setTimeout(240_000);
  await signUp(page);
  await addInvoice(page);
  await page.reload();
  for (const section of ['home', 'debtors', 'recognize', 'templates', 'reports', 'settings']) {
    await page.goto(`/app?section=${section}`);
    await expect(page.locator('.rc-page').first()).toBeVisible();
    for (const width of [320, 390, 600, 768, 900, 1024, 1280, 1600]) {
      await page.setViewportSize({ width, height: 800 });
      await page.waitForTimeout(80);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
        `${section} ${width}`
      ).toBeLessThanOrEqual(1);
    }
  }
});
