(() => {
  "use strict";

  const auth = window.LandScopeAuth;
  const form = document.getElementById("login-form");
  const errorEl = document.getElementById("login-error");
  const username = document.getElementById("username");
  const fullNameInput = document.getElementById("full-name");
  const fullNameField = document.getElementById("fullname-field");
  const passwordSection = document.getElementById("password-section");
  const password = document.getElementById("password");
  const confirmation = document.getElementById("password-confirmation");
  const confirmationField = document.getElementById("confirmation-field");
  const passwordHint = document.getElementById("password-hint");
  const submit = form.querySelector('[type="submit"]');
  const loginSubactions = document.getElementById("login-subactions");
  const backWrap = document.getElementById("back-to-password-wrap");
  const linkSentBox = document.getElementById("link-sent-box");
  const linkSentMsg = document.getElementById("link-sent-message");
  const devLinkBox = document.getElementById("dev-link-box");
  const devLinkAnchor = document.getElementById("dev-link-anchor");
  const resendBtn = document.getElementById("resend-link-btn");

  const params = new URLSearchParams(location.search);
  const nextUrl = auth.safeNextUrl(params.get("next"));

  // mode: "login" | "register" | "magic_login" | "password_reset"
  let mode = params.get("mode") === "register" ? "register" : "login";
  let lastLinkEmail = "";
  let lastLinkPurpose = "verify_email";
  let cooldownTimer = null;

  function showError(text, withVerifyResend = false, emailForResend = "") {
    errorEl.replaceChildren();
    const span = document.createElement("span");
    span.textContent = text;
    errorEl.append(span);
    if (withVerifyResend && emailForResend) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "auth-inline-action";
      btn.textContent = "Отправить ссылку подтверждения ещё раз";
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        await requestLinkOnly(emailForResend, "verify_email");
      });
      errorEl.append(" ", btn);
    }
    errorEl.hidden = false;
  }

  function startCooldown(seconds) {
    clearInterval(cooldownTimer);
    let left = Math.max(0, Number(seconds) || 0);
    const update = () => {
      if (left <= 0) {
        clearInterval(cooldownTimer);
        resendBtn.disabled = false;
        resendBtn.textContent = "Отправить повторно";
      } else {
        resendBtn.disabled = true;
        resendBtn.textContent = `Повторно через ${left} сек.`;
        left -= 1;
      }
    };
    update();
    if (left > 0) cooldownTimer = setInterval(update, 1000);
  }

  function showLinkResult(linkInfo, message) {
    form.hidden = true;
    linkSentBox.hidden = false;
    lastLinkEmail = linkInfo?.email || username.value.trim();
    lastLinkPurpose = linkInfo?.purpose || lastLinkPurpose;
    linkSentMsg.textContent =
      message ||
      `Одноразовая ссылка отправлена на ${lastLinkEmail}. Она действует 15 минут. Проверьте папку «Спам».`;
    if (linkInfo?.devLink) {
      devLinkAnchor.href = linkInfo.devLink;
      devLinkBox.hidden = false;
    } else {
      devLinkBox.hidden = true;
    }
    startCooldown(linkInfo?.cooldownSeconds ?? 60);
  }

  function setMode(nextMode) {
    mode = nextMode;
    form.hidden = false;
    linkSentBox.hidden = true;
    errorEl.hidden = true;
    password.value = "";
    confirmation.value = "";
    [username, fullNameInput, password, confirmation].forEach((f) => f.removeAttribute("aria-invalid"));

    const isReg = mode === "register";
    const isPass = mode === "login" || isReg;

    fullNameField.hidden = !isReg;
    passwordSection.hidden = !isPass;
    password.required = isPass;
    confirmationField.hidden = !isReg;
    confirmation.required = isReg;
    passwordHint.hidden = !isReg;
    password.autocomplete = isReg ? "new-password" : "current-password";

    loginSubactions.hidden = mode !== "login";
    backWrap.hidden = mode !== "magic_login" && mode !== "password_reset";

    document.getElementById("mode-login").setAttribute("aria-pressed", String(mode !== "register"));
    document.getElementById("mode-register").setAttribute("aria-pressed", String(isReg));

    const h2 = document.querySelector(".form-heading h2");
    const sub = document.querySelector(".form-heading p");
    if (mode === "register") {
      h2.textContent = "Создать аккаунт";
      sub.textContent = "Зарегистрируйтесь для доступа к «оценщик-плюс».";
      submit.textContent = "Зарегистрироваться";
    } else if (mode === "magic_login") {
      h2.textContent = "Вход по ссылке";
      sub.textContent = "Пришлём одноразовую ссылку для входа на вашу почту.";
      submit.textContent = "Отправить ссылку для входа";
    } else if (mode === "password_reset") {
      h2.textContent = "Сброс пароля";
      sub.textContent = "Пришлём одноразовую ссылку для задания нового пароля.";
      submit.textContent = "Отправить ссылку для сброса";
    } else {
      h2.textContent = "Вход в аккаунт";
      sub.textContent = "Введите почту и пароль для доступа к «оценщик-плюс».";
      submit.textContent = "Войти";
    }
  }

  async function requestLinkOnly(email, purpose) {
    errorEl.hidden = true;
    try {
      const resp = await fetch("/api/auth/links/request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, purpose }),
        signal: AbortSignal.timeout(20000),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 429) {
        if (!linkSentBox.hidden) startCooldown(data.retryAfterSeconds ?? 60);
        showError(auth.extractErrorMessage(data, "Слишком частые запросы. Подождите немного."));
        return false;
      }
      if (!resp.ok) {
        showError(auth.extractErrorMessage(data, "Не удалось сформировать ссылку."));
        return false;
      }
      showLinkResult(data.link, data.message);
      return true;
    } catch {
      showError("Нет связи с сервером. Проверьте подключение и повторите.");
      return false;
    }
  }

  async function completeAuthSession(data) {
    auth.setSession({
      token: data.accessToken,
      userId: data.user?.id,
      email: data.user?.email,
      fullName: data.user?.fullName,
    });
    const bound = await auth.ensureDeviceBound();
    if (bound.ok) {
      location.replace(nextUrl);
      return;
    }
    if (bound.limitReached) {
      auth.showDeviceLimitModal(bound.devices, bound.maxDevices, () => {
        location.replace(nextUrl);
      });
      return;
    }
    showError(bound.detail || "Не удалось привязать устройство.");
  }

  document.getElementById("mode-login").addEventListener("click", () => setMode("login"));
  document.getElementById("mode-register").addEventListener("click", () => setMode("register"));
  document.getElementById("mode-magic").addEventListener("click", () => setMode("magic_login"));
  document.getElementById("mode-reset").addEventListener("click", () => setMode("password_reset"));
  document.getElementById("back-to-password").addEventListener("click", () => setMode("login"));
  document.getElementById("change-email").addEventListener("click", () => setMode(mode === "register" ? "register" : "login"));

  document.getElementById("show-password").addEventListener("click", (event) => {
    const visible = password.type === "password";
    password.type = visible ? "text" : "password";
    event.currentTarget.setAttribute("aria-pressed", String(visible));
    event.currentTarget.setAttribute("aria-label", visible ? "Скрыть пароль" : "Показать пароль");
  });

  document.getElementById("show-confirmation").addEventListener("click", (event) => {
    const visible = confirmation.type === "password";
    confirmation.type = visible ? "text" : "password";
    event.currentTarget.setAttribute("aria-pressed", String(visible));
    event.currentTarget.setAttribute("aria-label", visible ? "Скрыть повтор пароля" : "Показать повтор пароля");
  });

  form.addEventListener("input", () => {
    errorEl.hidden = true;
    [username, fullNameInput, password, confirmation].forEach((f) => f.removeAttribute("aria-invalid"));
  });

  resendBtn.addEventListener("click", async () => {
    if (!lastLinkEmail || resendBtn.disabled) return;
    resendBtn.disabled = true;
    await requestLinkOnly(lastLinkEmail, lastLinkPurpose);
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    errorEl.hidden = true;

    const fullNameRe = /^[A-Za-zА-Яа-яЁё0-9 !#%&'*+\-/=?_~.,]+$/u;
    const showFieldError = (field, message) => {
      field.setAttribute("aria-invalid", "true");
      showError(message);
      field.focus();
    };

    const emailCheck = auth.validateEmail(username.value);
    if (!emailCheck.ok) {
      showFieldError(username, emailCheck.error);
      return;
    }
    const email = emailCheck.value;

    if (mode === "magic_login" || mode === "password_reset") {
      const prevLabel = submit.textContent;
      submit.disabled = true;
      submit.textContent = "Отправляем…";
      try {
        lastLinkPurpose = mode;
        await requestLinkOnly(email, mode);
      } finally {
        submit.disabled = false;
        submit.textContent = prevLabel;
      }
      return;
    }

    if (mode === "register") {
      const rawFullName = fullNameInput.value;
      const trimmedFullName = rawFullName.trim();
      if (rawFullName && !trimmedFullName) {
        showFieldError(fullNameInput, "Имя не может состоять из пробелов.");
        return;
      }
      if (trimmedFullName.length > 255) {
        showFieldError(fullNameInput, "Имя не должно превышать 255 символов.");
        return;
      }
      if (trimmedFullName && !fullNameRe.test(trimmedFullName)) {
        showFieldError(fullNameInput, "Имя содержит недопустимые символы.");
        return;
      }
    }

    if (mode === "register") {
      const passwordCheck = auth.validatePassword(password.value, "Пароль", { email, fullName: fullNameInput.value.trim() });
      if (!passwordCheck.ok) {
        showFieldError(password, passwordCheck.error);
        return;
      }
    } else {
      if (!password.value) {
        showFieldError(password, "Введите пароль.");
        return;
      }
      if (!password.value.trim()) {
        showFieldError(password, "Пароль не может состоять из пробелов.");
        return;
      }
      if (auth.utf8BytesLength(password.value) > 72) {
        showFieldError(password, "Пароль слишком длинный.");
        return;
      }
    }

    if (mode === "register") {
      if (!confirmation.value) {
        showFieldError(confirmation, "Повторите пароль.");
        return;
      }
      if (password.value !== confirmation.value) {
        showFieldError(confirmation, "Пароли не совпадают.");
        return;
      }
    }

    submit.disabled = true;
    const prevLabel = submit.textContent;
    submit.textContent = mode === "register" ? "Создаём аккаунт…" : "Входим…";

    try {
      if (mode === "register") {
        const body = { email, password: password.value };
        const fn = fullNameInput.value.trim();
        if (fn) body.fullName = fn;

        const resp = await fetch("/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: AbortSignal.timeout(20000),
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.status === 201) {
          lastLinkPurpose = "verify_email";
          showLinkResult(data.link, data.message);
          return;
        }
        if (resp.status === 409) username.setAttribute("aria-invalid", "true");
        showError(auth.extractErrorMessage(data, "Не удалось зарегистрироваться."));
        return;
      }

      const loginBody = { email, password: password.value };
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(loginBody),
        signal: AbortSignal.timeout(20000),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.accessToken) {
        await completeAuthSession(data);
        return;
      }
      if (resp.status === 403 && /подтвердите email/i.test(data.detail || "")) {
        showError(auth.extractErrorMessage(data), true, email);
        return;
      }
      if (resp.status === 401) {
        username.setAttribute("aria-invalid", "true");
        password.setAttribute("aria-invalid", "true");
        password.value = "";
        password.focus();
      }
      showError(auth.extractErrorMessage(data, "Не удалось войти в аккаунт."));
    } catch {
      showError("Нет связи с сервером. Проверьте подключение и повторите.");
    } finally {
      submit.disabled = false;
      submit.textContent = prevLabel;
    }
  });

  // Если сессия ещё живая — не заставляем входить заново: привязываем устройство
  // и сразу уводим на нужную страницу (или показываем модалку лимита).
  const wantsAnotherAccount = params.get("mode") === "register" || params.get("reauth") === "1";
  if (auth.getSession().token && !wantsAnotherAccount) {
    auth
      .ensureDeviceBound()
      .then((bound) => {
        if (bound.ok) {
          location.replace(nextUrl);
          return;
        }
        if (bound.limitReached) {
          auth.showDeviceLimitModal(bound.devices, bound.maxDevices, () => location.replace(nextUrl));
          return;
        }
        if (bound.unauthenticated) auth.clearSession();
      })
      .catch(() => {});
  }

  setMode(mode);
})();
