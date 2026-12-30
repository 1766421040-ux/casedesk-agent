import { expect, test } from "@playwright/test";
import { mkdir } from "node:fs/promises";

test("审批原文、改绑后的商家流水和退款余额", async ({ page }) => {
  const destination = "output/playwright/receipt";
  await mkdir(destination, { recursive: true });
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const navigate = (name: string) =>
    page
      .getByRole("navigation")
      .getByRole("button", { name: new RegExp("^" + name) })
      .click();
  const dialog = page.getByRole("dialog");
  const title = page.locator(".detail-heading h2");
  const card = page
    .locator(".approval-card")
    .filter({ hasText: "申请退耳机差价" });

  await test.step("按客户要求申请退差价", async () => {
    await page.goto("/");
    await button("进入 CaseDesk").click();
    await button("新建工单").click();
    await button("试填 55.50 元退款").click();
    await expect(dialog.getByLabel("关联订单")).toHaveValue("AURORA-1001");
    await button("创建工单").click();
    await expect(title).toHaveText("申请退耳机差价");
    await button("核对当前资料").click();
    await expect(page.locator(".policy-check article")).toContainText(
      "55.50 元",
    );
    await button("运行 Agent").click();
    await expect(button("前往审批中心")).toBeVisible();
    await button("退出登录").click();
  });

  await test.step("主管核对申请原文和政策", async () => {
    await button("审批主管").click();
    await button("进入 CaseDesk").click();
    await navigate("审批中心");
    await card
      .getByRole("textbox", { name: /^审批意见/ })
      .fill("耳机订单实付 299 元，已核对客户申请的差价，同意退 55.50 元。");
    await card.locator(".approval-request summary").click();
    await card.locator(".approval-evidence summary").click();
    await expect(card.locator(".approval-evidence code")).toHaveText([
      "aurora-refund:v1:1",
      "aurora-refund:v1:2",
    ]);
    await page.mouse.move(0, 0);
    await card.screenshot({ path: destination + "/approval-source.png" });
    await button("批准并执行").click();
    await expect(card).toContainText("待登记");
  });

  const approvalId = await card.locator("footer code").innerText();
  await test.step("将同一工单改绑另一笔订单", async () => {
    await navigate("工单工作台");
    await page
      .locator(".ticket-card")
      .filter({ hasText: "申请退耳机差价" })
      .click();
    await button("重新打开").click();
    await dialog.getByLabel("处理说明").fill("客户另询蓝牙音箱的保修情况。");
    await button("确认重新打开").click();
    await button("补充 / 修改").click();
    await dialog.getByLabel("工单标题").fill("音箱还有保修期吗");
    await dialog.getByLabel("问题描述").fill("顺便帮我看看音箱在不在保修期。");
    await dialog.getByLabel("关联订单").selectOption("AURORA-1002");
    await button("保存修改").click();
    await expect(title).toHaveText("音箱还有保修期吗");
  });

  await test.step("按原审批登记并回查同一笔商家流水", async () => {
    await navigate("审批中心");
    const search = page.waitForResponse((r) => {
      const url = new URL(r.url());
      return (
        url.pathname === "/api/reviews" &&
        url.searchParams.get("q") === "AURORA-1001"
      );
    });
    await page.getByLabel("搜索审批").fill("AURORA-1001");
    await search;
    await expect(card).toContainText("改绑 AURORA-1002");
    await expect(card.locator("footer code")).toHaveText(approvalId);
    await card.locator(".approval-request summary").click();
    await button("登记并核对").click();
    await expect(card).toContainText("历史流水 #1");
    await button("再次核对").click();
    await expect(page.getByRole("status")).toContainText(
      "商家流水 #1 仍与本地记录一致",
    );
    await expect(card.locator(".receipt-box")).toContainText("AURORA-1001");
    await expect(button("再次核对")).toBeEnabled();
    await page.mouse.move(0, 0);
    await card.screenshot({ path: destination + "/approval-receipt.png" });
    await navigate("审计日志");
    const audit = page.locator("tbody tr").filter({ hasText: "核对商家回执" });
    await audit.getByRole("button", { name: "查看对应审批" }).click();
    await expect(card.locator("footer code")).toHaveText(approvalId);
    await button("退出登录").click();
  });

  await test.step("换回客服核对余额，确认没有新申请", async () => {
    await button("进入 CaseDesk").click();
    await button("新建工单").click();
    await button("试填额度咨询").click();
    await button("创建工单").click();
    await expect(title).toHaveText("申请退款");
    await button("核对当前资料").click();
    const check = page.locator(".policy-check");
    await expect(check).toContainText("243.50 元");
    await page.mouse.move(0, 0);
    await check.screenshot({ path: destination + "/approval-balance.png" });
    await button("运行 Agent").click();
    await expect(page.locator(".answer-text")).toContainText("243.50 元");
    await expect(button("前往审批中心")).toHaveCount(0);
    await navigate("审批中心");
    await expect(page.locator(".approval-card")).toHaveCount(1);
    await expect(card.locator("footer code")).toHaveText(approvalId);
  });
  console.log("已保存三张工作台截图到 frontend/" + destination);
});
