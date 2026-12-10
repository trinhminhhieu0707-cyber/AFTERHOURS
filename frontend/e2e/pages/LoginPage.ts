import { expect, type Page } from "@playwright/test";

export class LoginPage {
  constructor(readonly page: Page) {}

  async goto(): Promise<void> {
    await this.page.goto("/login");
    await expect(this.page.getByRole("heading", { name: "Đăng nhập" })).toBeVisible();
  }

  async login(email: string, password: string): Promise<void> {
    await this.page.getByLabel("Email").fill(email);
    await this.page.getByLabel("Mật khẩu").fill(password);
    await this.page.getByRole("button", { name: "Đăng nhập" }).click();
  }

  async clickDemoLogin(): Promise<void> {
    const demoBtn = this.page.getByRole("button", { name: /Trải nghiệm nhanh/i });
    await expect(demoBtn).toBeVisible();
    await demoBtn.click();
  }
}

