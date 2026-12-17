(async () => {
  "use strict";

  const auth = window.LandScopeAuth;
  const params = new URLSearchParams(location.search);
  const token = (params.get("token") || "").trim();
  const titleEl = document.getElementById("link-title");
  const subtitleEl = document.getElementById("link-subtitle");
  const errorEl = document.getElementById("login-error");
  const confirmWrap = document.getElementById("link-confirm-wrap");
  const confirmBtn = document.getElementById("link-confirm-btn");
  const resetForm = document.getElementById("reset-password-form");
  const inviteAuthWrap = document.getElementById("invite-auth-wrap");

  function setError(msg) {
    errorEl.textContent = msg;
    errorEl.hidden = false;
  }

  async function finishLogin(data, dest = "/") {
    auth.setSession({
      token: data.accessToken,
      userId: data.user?.id,
      email: data.user?.email,
      fullName: data.user?.fullName,
    });
    const bound = await auth.ensureDeviceBound();
    if (bound.ok) {
      location.replace(dest);
      return;
    }
    if (bound.limitReached) {
      auth.showDeviceLimitModal(bound.devices, bound.maxDevices, () => location.replace(dest));
      return;
    }
    setError(bound.detail || "Не удалось привязать устройство.");
  }

  if (!token) {
    titleEl.textContent = "Ссылка неполная";
    subtitleEl.textContent = "В адресе отсутствует токен подтверждения.";
    setError("Запросите новую ссылку на странице входа.");
    return;
  }

  const verifyResp = await fetch("/api/auth/links/verify?token=" + encodeURIComponent(token), { cache: "no-store" });
  const verifyData = await verifyResp.json().catch(() => ({}));
  if (!verifyResp.ok || !verifyData.valid) {
    titleEl.textContent = "Ссылка недействительна";
    subtitleEl.textContent = "Срок действия истёк или ссылка уже использована.";
    setError(auth.extractErrorMessage(verifyData, "Запросите новую одноразовую ссылку."));
    return;
  }

  const purpose = verifyData.purpose;
  const email = verifyData.email;

  if (purpose === "verify_email" || purpose === "magic_login") {
    titleEl.textContent = purpose === "verify_email" ? "Подтверждение почты" : "Вход в аккаунт";
    subtitleEl.textContent = `Аккаунт: ${email}`;
    confirmWrap.hidden = false;
    confirmBtn.textContent = purpose === "verify_email" ? "Подтвердить почту и войти" : "Войти в аккаунт";
    confirmBtn.addEventListener("click", async () => {
      confirmBtn.disabled = true;
      errorEl.hidden = true;
      try {
        const resp = await fetch("/api/auth/links/consume", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(auth.extractErrorMessage(data, "Не удалось подтвердить ссылку."));
        await finishLogin(data, "/");
      } catch (err) {
        setError(err.message || "Ошибка подтверждения.");
        confirmBtn.disabled = false;
      }
    });
    return;
  }

  if (purpose === "password_reset") {
    titleEl.textContent = "Новый пароль";
    subtitleEl.textContent = `Задайте новый пароль для ${email}`;
    resetForm.hidden = false;
    const p1Input = document.getElementById("new-password");
    const p2Input = document.getElementById("new-password-repeat");
    const setFieldError = (field, msg) => {
      field.setAttribute("aria-invalid", "true");
      setError(msg);
      field.focus();
    };
    resetForm.addEventListener("input", () => {
      errorEl.hidden = true;
      p1Input.removeAttribute("aria-invalid");
      p2Input.removeAttribute("aria-invalid");
    });
    resetForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      errorEl.hidden = true;
      p1Input.removeAttribute("aria-invalid");
      p2Input.removeAttribute("aria-invalid");
      const p1 = p1Input.value;
      const p2 = p2Input.value;
      const p1Check = auth.validatePassword(p1, "Новый пароль", { email });
      if (!p1Check.ok) {
        setFieldError(p1Input, p1Check.error);
        return;
      }
      if (!p2) {
        setFieldError(p2Input, "Повторите новый пароль.");
        return;
      }
      if (p1 !== p2) {
        setFieldError(p2Input, "Пароли не совпадают.");
        return;
      }
      const btn = document.getElementById("reset-submit-btn");
      btn.disabled = true;
      try {
        const resp = await fetch("/api/auth/links/consume", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token, newPassword: p1 }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(auth.extractErrorMessage(data, "Не удалось обновить пароль."));
        await finishLogin(data, "/");
      } catch (err) {
        setError(err.message || "Ошибка сброса пароля.");
        btn.disabled = false;
      }
    });
    return;
  }

  if (purpose === "org_invite") {
    titleEl.textContent = "Приглашение в команду";
    subtitleEl.textContent = `Приглашение выписано на ${email}`;
    const session = auth.getSession();
    const curUrl = encodeURIComponent(location.pathname + location.search);

    if (!session.token) {
      document.getElementById("invite-login-link").href = "/login.html?next=" + curUrl;
      document.getElementById("invite-register-link").href = "/login.html?mode=register&next=" + curUrl;
      inviteAuthWrap.hidden = false;
      return;
    }

    confirmWrap.hidden = false;
    confirmBtn.textContent = "Принять приглашение";
    confirmBtn.addEventListener("click", async () => {
      confirmBtn.disabled = true;
      errorEl.hidden = true;
      try {
        const resp = await fetch("/api/org/invite/accept", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(auth.extractErrorMessage(data, "Не удалось принять приглашение."));
        location.replace("/profile.html#team");
      } catch (err) {
        setError(err.message || "Ошибка принятия приглашения.");
        confirmBtn.disabled = false;
        if (String(err.message || "").includes("другой email")) {
          document.getElementById("invite-login-link").textContent = "Войти другим аккаунтом";
          document.getElementById("invite-login-link").href = "/login.html?next=" + curUrl;
          inviteAuthWrap.hidden = false;
        }
      }
    });
  }
})().catch(() => {
  const errEl = document.getElementById("login-error");
  errEl.textContent = "Ошибка проверки ссылки. Обновите страницу.";
  errEl.hidden = false;
});