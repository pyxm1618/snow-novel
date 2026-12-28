import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

async function indexedChapter(page: Page, text: string) {
  await page.goto("/");
  await button(page, "注册新账号").click();
  await page.getByLabel("账号").fill("book_" + randomUUID());
  await page.getByLabel("密码").fill(randomUUID());
  await button(page, "注册并进入书架").click();
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("候潮");
  await button(page, "开始写作").click();
  await page.getByRole("textbox", { name: "小说正文" }).click();
  await page.keyboard.insertText(text);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 18000,
  });
}

test("全书可翻页查到章节推断，取消或记录已失效时不误报移除成功", async ({
  page,
}) => {
  await indexedChapter(page, "景秋决定等船。");
  const ids = Array.from({ length: 25 }, () => randomUUID());
  // The page is deliberately out of date. The correction itself goes to the real API.
  await page.route("**/memory?section=all&page=1&*", async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    const view = await response.json();
    const chapter_id = view.page_info.chapter_ids[0];
    view.goals = ids.map((id, index) => ({
      id,
      chapter_id,
      kind: "实写推断",
      title: "推测" + (index + 1),
      summary: "等待渡船",
      evidence: [],
    }));
    view.goals.push({
      id: randomUUID(),
      kind: "作者目标",
      title: "明确要求",
      summary: "保持留白",
      evidence: [],
    });
    await route.fulfill({ response, json: view });
  });
  await button(page, "候潮").click();
  await button(page, "大纲与目标").click();
  const records = page.locator(".planCompare article");
  await expect(records).toHaveCount(24);
  await page
    .getByRole("navigation", { name: "目标与推断分页" })
    .getByText("下一页")
    .click();
  await expect(records).toHaveCount(2);
  await expect(
    records.filter({ hasText: "明确要求" }).getByText("移除推断"),
  ).toHaveCount(0);
  const item = records.filter({ hasText: "推测25" });
  let writes = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/memory/correct")) writes++;
  });
  page.once("dialog", (dialog) => dialog.dismiss());
  await item.getByRole("button", { name: "移除推断" }).click();
  await expect(item).toBeVisible();
  expect(writes).toBe(0);
  const result = page.waitForResponse((r) =>
    r.url().endsWith("/memory/correct"),
  );
  page.once("dialog", (dialog) => dialog.accept());
  await item.getByRole("button", { name: "移除推断" }).click();
  const response = await result;
  expect(response.status()).toBe(404);
  expect(response.request().postDataJSON()).toMatchObject({
    kind: "goals",
    action: "dismiss",
    id: ids[24],
    base_version: expect.any(Number),
    revision: expect.any(Number),
  });
  await expect(item.getByRole("alert")).toContainText("原记录已不在当前书稿");
  await expect(item.getByRole("button", { name: "移除推断" })).toBeEnabled();
  expect(writes).toBe(1);
});

test("查全书的世界与时间保留条件，不把时间状语显示成已复原的物件", async ({
  page,
}, info) => {
  const rule = "炎玉扣有一条例外，月圆时会自动复原。";
  await indexedChapter(page, rule);
  await page
    .getByRole("button", { name: /查全书/ })
    .first()
    .click();
  await page
    .getByRole("button", { name: /世界与时间/ })
    .first()
    .click();
  await expect(
    page.getByRole("heading", { name: rule, exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "月圆时会自动", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.locator("article.entry").filter({ hasText: rule }),
  ).toHaveCount(1);
  await page.screenshot({ path: info.outputPath("world-rule.png") });
});
