import { expect, test } from "@playwright/test";
import { DoorsPage } from "./pages/DoorsPage";
import { LoginPage } from "./pages/LoginPage";

test.describe("E2E-02: 3 Blind Doors multi-user simultaneous reveal & privacy invariant", () => {
  test("two isolated browsers match on Door 1 and strictly hide Door 2 partner answer until both submit", async ({
    browser,
  }) => {
    const ctxA = await browser.newContext();
    const ctxB = await browser.newContext();
    const pageA = await ctxA.newPage();
    const pageB = await ctxB.newPage();

    const stamp = Date.now().toString().slice(-6);
    const r1A = `Người A mở Cánh cửa I cho đêm ${stamp}: mùi mưa ngoài ban công làm mình nhớ năm đại học.`;
    const r1B = `Người B bước vào Cánh cửa I (${stamp}): bản nhạc cũ vừa phát lại làm mình thấy hoài niệm.`;
    const secretR2A = `SECRET_R2_ONLY_VISIBLE_AFTER_BOTH_${stamp}`;
    const r2B = `Câu trả lời Vòng 2 của Người B (${stamp}) để cùng mở khóa.`;

    try {
      // Login User A (seeded member) and User B (seeded mod) in isolated cookie jars.
      const loginA = new LoginPage(pageA);
      await loginA.goto();
      await loginA.login("member@afterhours.example", "DevMemberPassword123!");
      await pageA.waitForURL(/\/tonight$/);

      const loginB = new LoginPage(pageB);
      await loginB.goto();
      await loginB.login("mod@afterhours.example", "DevModeratorPassword123!");
      await pageB.waitForURL(/\/tonight$/);

      const doorsA = new DoorsPage(pageA);
      const doorsB = new DoorsPage(pageB);

      // Clean up any leftover open door sessions so the test is 100% repeatable.
      await doorsA.closeAllOpenSessionsViaApi();
      await doorsB.closeAllOpenSessionsViaApi();

      // 1. User A enters 'Hoài niệm' Door 1 -> waiting_match.
      await doorsA.gotoLobby();
      await doorsA.openMoodDoorCard("Hoài niệm");
      const sessionUrlA = await doorsA.submitDoor1(r1A);
      await expect(pageA.getByText(/Đang chờ một người lạ cùng tâm trạng/i)).toBeVisible();

      // 2. User B opens lobby -> sees glowing badge '✦ Có người đang chờ' on 'Hoài niệm' -> instant match!
      await doorsB.gotoLobby();
      const nostalgicCardB = pageB.getByRole("button", { name: /Hoài niệm/ }).first();
      await expect(nostalgicCardB).toContainText("Có người đang chờ");
      await nostalgicCardB.click();
      const sessionUrlB = await doorsB.submitDoor1(r1B);
      expect(sessionUrlB).toBe(sessionUrlA);

      // Door 1 is immediately unlocked for User B (sees User A's exact Door 1 text!).
      await expect(pageB.getByText(r1A)).toBeVisible();
      await expect(pageB.getByText(r1B)).toBeVisible();

      // 3. SIMULTANEOUS REVEAL PRIVACY INVARIANT (Door 2):
      // User A submits Door 2 first -> User B reloads BEFORE answering and MUST NOT see A's text!
      await pageA.reload();
      await doorsA.submitActiveRound(2, secretR2A);
      await expect(pageA.getByText(secretR2A)).toBeVisible();
      await expect(pageA.getByText(/Đang chờ người lạ gửi câu trả lời/i)).toBeVisible();

      await pageB.reload();
      await expect(pageB.getByText(/Người lạ bên kia đã gửi câu trả lời rồi/i)).toBeVisible();
      // CRITICAL PRIVACY ASSERTION: User A's secret Door 2 answer is strictly absent from User B's DOM!
      await expect(pageB.locator("body")).not.toContainText(secretR2A);

      // 4. User B submits Door 2 -> BOTH answers unlock simultaneously on screen!
      await doorsB.submitActiveRound(2, r2B);
      await expect(pageB.getByText(secretR2A)).toBeVisible();
      await expect(pageB.getByText(r2B)).toBeVisible();

      await pageA.reload();
      await expect(pageA.getByText(r2B)).toBeVisible();

      // Clean up after verification.
      await doorsA.closeAllOpenSessionsViaApi();
    } finally {
      await ctxA.close();
      await ctxB.close();
    }
  });
});

