import { expect, test } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL;
const deviceIp = process.env.E2E_DEVICE_IP;

test.skip(
  !baseURL || !deviceIp,
  "Set E2E_BASE_URL and E2E_DEVICE_IP to run the lab browser test",
);

test("adds a lab device and sees its bandwidth graphs", async ({ page }) => {
  await page.goto(baseURL!);
  await page.getByRole("button", { name: "Devices" }).click();
  await page.getByRole("button", { name: /add device/i }).click();
  await expect(
    page.getByRole("heading", { name: "Add device" }),
  ).toBeVisible();

  const name = `E2E lab ${Date.now()}`;
  await page.getByLabel("Device name").fill(name);
  await page.getByLabel("IP address").fill(deviceIp!);
  await page.getByLabel("Check type").selectOption("snmp");

  const credential = page.getByLabel("Credential profile");
  const credentialIds = await credential
    .locator("option")
    .evaluateAll((options) =>
      options
        .map((option) => (option as HTMLOptionElement).value)
        .filter((value) => value !== ""),
    );
  test.skip(
    credentialIds.length === 0,
    "Create an SNMP credential profile before running this test",
  );
  await credential.selectOption(credentialIds[0]);

  await page.getByRole("button", { name: "Save device" }).click();

  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Device bandwidth" }),
  ).toBeVisible();
  await expect(
    page.getByRole("img", { name: `${name} aggregate bandwidth and utilization` }),
  ).toBeVisible();
  await expect(page.getByText("Interface utilization")).toBeVisible();

  await expect(
    page.getByRole("heading", { name: /^Bandwidth · / }),
  ).toBeVisible({ timeout: 180_000 });
  await expect(
    page.getByRole("img", { name: /bandwidth and utilization/ }),
  ).toHaveCount(2);
});
