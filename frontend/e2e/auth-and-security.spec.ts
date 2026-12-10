import { expect, test } from "@playwright/test";
import { LoginPage } from "./pages/LoginPage";

test.describe("E2E-01: Auth negative validation, route guard & Demo Quick-Login", () => {
  test("redirects unauthenticated visitors from /tonight to /login with next parameter", async ({ page }) => {
    await page.goto("/tonight");
    await page.waitForURL(/\/login\?next=%2Ftonight/);
    await expect(page.getByRole("heading", { name: "Đăng nhập" })).toBeVisible();
  });

  test("shows calm Vietnamese error copy on invalid credentials without leaking raw codes", async ({ page }) => {
    const loginPage = new LoginPage(page);
    await loginPage.goto();
    await loginPage.login("member@afterhours.example", "WrongPassword999!");

    await expect(page.getByText("Email hoặc mật khẩu không đúng.")).toBeVisible();
    await expect(page.getByText("INVALID_CREDENTIALS")).not.toBeVisible();
  });

  test("logs in with 1-click Demo Mode and preserves HttpOnly session across reload", async ({ page }) => {
    const loginPage = new LoginPage(page);
    await loginPage.goto();
    await loginPage.clickDemoLogin();

    await page.waitForURL(/\/tonight$/);
    await expect(page.getByText(/Những ô cửa sổ còn sáng đèn/i)).toBeVisible();

    // Session persists cleanly via HttpOnly cookie after full reload.
    await page.reload();
    await expect(page).toHaveURL(/\/tonight$/);
    await expect(page.getByText(/Những ô cửa sổ còn sáng đèn/i)).toBeVisible();
  });
});

