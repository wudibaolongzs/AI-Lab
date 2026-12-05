
const {test,expect}=require('@playwright/test');
test('search submits by mobile tap and desktop Enter with visible page numbers', async ({browser, baseURL}) => {
  const mobile = await browser.newPage({baseURL, viewport: {width: 360, height: 800}, hasTouch: true});
  try {
    await mobile.goto('/');
    await mobile.locator('#catalog-query').fill('bank-cpp-001');
    await mobile.getByRole('button', {name: '搜索', exact: true}).tap();
    await expect(mobile.locator('#catalog-status')).toHaveText('共 1 道题');
    await expect(mobile.locator('#catalog-page')).toHaveText('第 1 页，共 1 页');
    expect(await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    await mobile.setViewportSize({width: 1280, height: 900});
    await mobile.locator('#catalog-query').fill('bank-py-001');
    await mobile.locator('#catalog-query').press('Enter');
    await expect(mobile.locator('#catalog-items article').first()).toContainText('Python');
  } finally {
    await mobile.close();
  }
});
test('imported practice catalog separates Python and C++', async ({page}) => {
  await page.goto('/');
  await page.getByRole('button', {name: '资料练习', exact: true}).click();
  const language = page.getByRole('group', {name: '编程语言'});
  const cards = page.locator('#catalog-items article');
  await language.getByRole('button', {name: 'C++', exact: true}).click();
  await expect(page.locator('#catalog-status')).toHaveText('共 150 道题');
  await expect(cards.first()).toContainText('C++');
  await cards.first().getByText('查看题目', {exact: true}).click();
  await expect(cards.first().locator('pre')).toContainText('std::string');
  await language.getByRole('button', {name: 'Python', exact: true}).click();
  await expect(cards.first()).toContainText('Python');
  await expect(page.locator('#catalog-status')).toHaveText('共 150 道题');
  await page.locator('#catalog-size').selectOption('48');
  await expect(cards).toHaveCount(48);
  await expect(page.locator('#catalog-page')).toHaveText('第 1 页，共 4 页');
  await page.locator('#catalog-jump').selectOption('4');
  await expect(cards).toHaveCount(6);
  await expect(page.locator('#catalog-next')).toBeDisabled();
  await page.setViewportSize({width: 390, height: 844});
  await cards.first().getByText('查看题目', {exact: true}).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await language.getByRole('button', {name: 'C++', exact: true}).click();
  await expect(page.locator('#catalog-jump')).toHaveValue('1');
  await expect(cards).toHaveCount(48);
});
test('catalog tag options come from the unified catalog', async ({page}) => {
  await page.goto('/');
  await expect(page.locator('#exercise-select')).toBeEnabled();
  await page.setViewportSize({width: 360, height: 800});
  await page.getByRole('button', {name: '资料练习', exact: true}).click();
  await page.locator('#catalog-topic-label').click();
  const tagSearch = page.getByRole('searchbox', {name: '查找筛选标签'});
  await tagSearch.fill('2020');
  await expect(page.getByRole('heading', {name: '年份', exact: true})).toBeVisible();
  await expect(page.getByRole('button', {name: '2020', exact: true})).toBeVisible();
  await tagSearch.fill('前缀');
  await page.getByRole('button', {name: '前缀', exact: true}).click();
  await expect(page.locator('#catalog-topic-label')).toContainText('前缀');
  await page.getByRole('group', {name: '编程语言'}).getByRole('button', {name: 'C++', exact: true}).click();
  await page.locator('#catalog-source').selectOption('本地导入题库');
  await expect(page.locator('#catalog-status')).toHaveText('共 6 道题');
  await expect(page.locator('#catalog-page')).toHaveText('第 1 页，共 1 页');
  await expect(page.locator('#catalog-items article')).toHaveCount(6);
  await expect(page.locator('#catalog-items article').first()).toContainText('C++');
});
test('catalog filters source, pages and preserves current draft',async({page})=>{
  await page.goto('/');
  await expect(page.locator('#exercise-select')).toBeEnabled();
  await page.locator('#code').fill('def average(nums):\n    return 123');
  await page.locator('#catalog-source').selectOption('Exercism Python');
  await expect(page.locator('#catalog-status')).toHaveText('共 20 道题');
  await expect(page.locator('#catalog-items article')).toHaveCount(12);
  await page.locator('#catalog-next').click();
  await expect(page.locator('#catalog-items article')).toHaveCount(8);
  await expect(page.locator('#code')).toHaveValue('def average(nums):\n    return 123');
  await page.locator('#catalog-items button').first().click();
  await expect(page.locator('#exercise-select')).not.toHaveValue('average');
  await page.locator('#exercise-select').selectOption('average');
  await expect(page.locator('#code')).toHaveValue('def average(nums):\n    return 123');
});
test('open source string task runs and explicitly lacks transfer',async({page})=>{
  await page.goto('/');
  const items=await (await page.request.get('/api/exercises')).json();
  const item=items.find(p=>p.id.includes('reverse'));
  expect(item).toBeTruthy();
  await expect(page.locator('#exercise-select')).toBeEnabled();
  await page.locator('#exercise-select').selectOption(item.id);
  await page.locator('#code').fill(item.signature+'\n    return '+item.parameters[0].name+'[::-1]');
  await page.locator('#run').click();
  await expect(page.locator('#result-label')).toContainText(item.id ? '/' : 'passed');
  await expect(page.locator('#learning-heading')).toContainText('暂未配置理解验证');
  await expect(page.locator('#learning-submit')).toBeDisabled();
  await expect(page.locator('#exercise-source')).toContainText('MIT');
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});
