import { expect, test, type Locator, type Page } from "@playwright/test";

const password = "DemoPass!2026";
const requestText =
  "这款音箱今天降到139元了，麻烦现在就给我提交20元的价保退款。";
const inquiry =
  "音箱降到139元了，我想知道价保的有效期。只咨询，请不要申请退款。";

async function openChecks(page: Page) {
  await page.getByLabel("工作邮箱").fill("reviewer@aurora.demo");
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "进入 CaseDesk" }).click();
  await page.getByRole("button", { name: "审批中心", exact: true }).click();
  await page.getByRole("button", { name: "漏单抽查", exact: true }).click();
  return page.getByRole("dialog", { name: "漏单抽查" });
}

type Item = {
  runId: string;
  ticketId: string;
  description: string;
  label: "yes" | "no" | "unsure" | null;
  group: "focus" | "random" | null;
};

async function postBatch(button: Locator, path: string) {
  const response = button
    .page()
    .waitForResponse(
      (r) =>
        new URL(r.url()).pathname === path && r.request().method() === "POST",
    );
  await button.click();
  const result = await response;
  expect(result.status()).toBe(200);
  const { batch }: { batch: { id: string; items: Item[] } } =
    await result.json();
  return batch;
}

test("主管重开同一批抽查，每条判断都能对应原工单，不建审批也不退款", async ({
  page,
  request,
}, testInfo) => {
  const login = await request.post("/api/auth/login", {
    data: { email: "agent@aurora.demo", password },
  });
  expect(login.status()).toBe(200);
  const headers = { Authorization: `Bearer ${(await login.json()).token}` };
  // Both messages leave the demo agent without a pending approval.
  for (const description of [requestText, inquiry]) {
    const created = await request.post("/api/tickets", {
      headers,
      data: {
        subject: "音箱价保",
        customerName: "演示客户",
        orderId: "AURORA-1002",
        description,
      },
    });
    expect(created.status()).toBe(201);
    const { ticket } = await created.json();
    const ran = await request.post(`/api/tickets/${ticket.id}/runs`, {
      headers,
      data: {},
    });
    expect(ran.status()).toBe(200);
    expect((await ran.json()).run).toMatchObject({
      status: "completed",
      approvalId: null,
    });
  }
  const get = async (path: string) => {
    const res = await request.get(`/api/${path}`, { headers });
    expect(res.status()).toBe(200);
    return res.json();
  };
  const stats = await get("stats");
  await page.goto("/");
  const form = await openChecks(page);
  await form.getByRole("spinbutton", { name: "抽查张数" }).fill("2");
  await form.getByRole("spinbutton", { name: "随机名额" }).fill("1");
  const batch = await postBatch(
    form.getByRole("button", { name: "开始抽查" }),
    "/api/spot-checks",
  );
  expect(batch.items).toHaveLength(2);
  expect(batch.items.every((i) => i.label === null && i.group === null)).toBe(
    true,
  );
  const details = () =>
    Promise.all(batch.items.map((i) => get(`tickets/${i.ticketId}`)));
  const before = await details();
  await expect(form.getByRole("radio")).toHaveCount(6);

  // The session is in memory. Authenticate again and resume the same sampled runs.
  await page.reload();
  const dialog = await openChecks(page);
  const submit = dialog.getByRole("button", { name: "提交判断" });
  await expect(submit).toBeDisabled();
  await expect(dialog.getByRole("radio", { checked: true })).toHaveCount(0);
  const names = { yes: "明确要求", no: "没有要求", unsure: "无法判断" };
  const expected = new Map<string, string>();
  // The random slot may contain an unrelated earlier scenario in the shared test database.
  for (const item of batch.items) {
    const card = dialog.locator(`[data-run-id="${item.runId}"]`);
    await expect(card).toContainText(item.description);
    const label =
      item.description === requestText
        ? "yes"
        : item.description === inquiry
          ? "no"
          : "unsure";
    expected.set(item.runId, label);
    await expect(submit).toBeDisabled();
    await card.getByRole("radio", { name: names[label] }).check();
  }
  await expect(submit).toBeEnabled();
  await testInfo.attach("spot-checks", {
    body: await dialog.screenshot(),
    contentType: "image/png",
  });
  const saved = await postBatch(submit, `/api/spot-checks/${batch.id}/labels`);
  expect(saved.id).toBe(batch.id);
  expect(new Map(saved.items.map((i) => [i.runId, i.label]))).toEqual(expected);
  expect(saved.items.map((i) => i.group).sort()).toEqual(["focus", "random"]);
  const found = [...expected.values()].filter((v) => v === "yes").length;
  await expect(dialog.getByRole("region", { name: "抽查结果" })).toContainText(
    `明确要求 ${found} 张`,
  );
  await dialog.getByText(/查看本批明细/).click();
  for (const item of saved.items) {
    const card = dialog.locator(`[data-run-id="${item.runId}"]`);
    await expect(card).toContainText(
      item.group === "focus" ? "优先抽取" : "随机抽取",
    );
  }
  expect(await details()).toEqual(before);
  expect(await get("stats")).toEqual(stats);
});
