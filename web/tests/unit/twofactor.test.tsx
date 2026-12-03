import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { TwoFactor } from "../../src/features/settings/TwoFactor";
import { BASE, renderWithApp } from "./helpers";
import { server } from "./server";

function serve(initial: { enabled: boolean; enrollment_pending: boolean; recovery_codes_remaining: number }) {
  let state = initial;
  const log: { confirm?: unknown; regenerate?: unknown; disable?: unknown } = {};
  server.use(
    http.get(`${BASE}/auth/mfa`, () => HttpResponse.json(state)),
    http.post(`${BASE}/auth/mfa/enroll`, () => {
      state = { enabled: false, enrollment_pending: true, recovery_codes_remaining: 0 };
      return HttpResponse.json({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP" });
    }),
    http.post(`${BASE}/auth/mfa/confirm`, async ({ request }) => {
      log.confirm = await request.json();
      state = { enabled: true, enrollment_pending: false, recovery_codes_remaining: 2 };
      return HttpResponse.json({ recovery_codes: ["aaaaa-bbbbb", "ccccc-ddddd"] });
    }),
    http.post(`${BASE}/auth/mfa/recovery-codes`, async ({ request }) => {
      log.regenerate = await request.json();
      return HttpResponse.json({ recovery_codes: ["eeeee-fffff"] });
    }),
    http.post(`${BASE}/auth/mfa/disable`, async ({ request }) => {
      log.disable = await request.json();
      state = { enabled: false, enrollment_pending: false, recovery_codes_remaining: 0 };
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return log;
}

describe("TwoFactor", () => {
  it("enrols, confirms with a code and shows the recovery codes once", async () => {
    const log = serve({ enabled: false, enrollment_pending: false, recovery_codes_remaining: 0 });
    renderWithApp(<TwoFactor />);
    await userEvent.click(await screen.findByRole("button", { name: "Set up two-factor" }));
    expect(await screen.findByLabelText("Setup key")).toHaveTextContent("JBSWY3DPEHPK3PXP");
    await userEvent.type(screen.getByLabelText("Code from the app"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Turn on" }));
    const region = await screen.findByRole("region", { name: "Recovery codes" });
    expect(region).toHaveTextContent("aaaaa-bbbbb");
    expect(log.confirm).toEqual({ code: "123456" });
    expect(screen.queryByLabelText("Setup key")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I have saved them" }));
    expect(screen.queryByRole("region", { name: "Recovery codes" })).not.toBeInTheDocument();
    expect(await screen.findByRole("status")).toHaveTextContent("Two-factor is on. 2 recovery codes left.");
  });

  it("shows the server's message for a wrong confirmation code", async () => {
    serve({ enabled: false, enrollment_pending: false, recovery_codes_remaining: 0 });
    server.use(
      http.post(`${BASE}/auth/mfa/confirm`, () =>
        HttpResponse.json({ error: { code: "authentication_failed", message: "Invalid code.", details: null, request_id: null } }, { status: 401 }),
      ),
    );
    renderWithApp(<TwoFactor />);
    await userEvent.click(await screen.findByRole("button", { name: "Set up two-factor" }));
    await userEvent.type(await screen.findByLabelText("Code from the app"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid code.");
    expect(screen.queryByRole("region", { name: "Recovery codes" })).not.toBeInTheDocument();
  });

  it("replaces recovery codes with a current code", async () => {
    const log = serve({ enabled: true, enrollment_pending: false, recovery_codes_remaining: 4 });
    renderWithApp(<TwoFactor />);
    await userEvent.click(await screen.findByRole("button", { name: "New recovery codes" }));
    await userEvent.type(screen.getByLabelText("Current code"), "654321");
    await userEvent.click(screen.getByRole("button", { name: "Replace recovery codes" }));
    expect(await screen.findByRole("region", { name: "Recovery codes" })).toHaveTextContent("eeeee-fffff");
    expect(log.regenerate).toEqual({ code: "654321" });
  });

  it("turns off only with the password and a code", async () => {
    const log = serve({ enabled: true, enrollment_pending: false, recovery_codes_remaining: 4 });
    renderWithApp(<TwoFactor />);
    await userEvent.click(await screen.findByRole("button", { name: "Turn off" }));
    const submit = screen.getByRole("button", { name: "Turn off two-factor" });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Password"), "correct horse");
    await userEvent.type(screen.getByLabelText(/Current code or a recovery code/), "123456");
    await userEvent.click(submit);
    await waitFor(() => { expect(log.disable).toEqual({ password: "correct horse", code: "123456" }); });
    expect(await screen.findByRole("button", { name: "Set up two-factor" })).toBeInTheDocument();
  });
});
