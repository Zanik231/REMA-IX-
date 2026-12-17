(() => {
  "use strict";

  // Стили модалки лимита устройств нужны на любой странице (в т.ч. login.html,
  // где account.js не подключён), поэтому подключаем их прямо здесь.
  if (!document.querySelector("link[data-device-modal-style]")) {
    const modalStyle = document.createElement("link");
    modalStyle.rel = "stylesheet";
    modalStyle.href = "/css/device-modal.css?v=2";
    modalStyle.dataset.deviceModalStyle = "";
    document.head.append(modalStyle);
  }

  const STORAGE_KEY = "landscope-auth-v1";
  const nativeFetch = window.fetch.bind(window);
  let bindPromise = null;
  let redirectPending = false;
  let rebindDepth = 0;

  function readSession() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }

  function writeSession(next) {
    try {
      if (!next || (!next.token && !next.deviceKey)) {
        localStorage.removeItem(STORAGE_KEY);
        localStorage.removeItem("landscope_token");
        localStorage.removeItem("landscope_device_key");
        return;
      }
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      if (next.token) localStorage.setItem("landscope_token", next.token);
      else localStorage.removeItem("landscope_token");
      if (next.deviceKey) localStorage.setItem("landscope_device_key", next.deviceKey);
      else localStorage.removeItem("landscope_device_key");
    } catch {}
  }

  function getSession() {
    return readSession();
  }

  function setSession(patch) {
    const prev = readSession();
    const next = { ...prev, ...patch };
    if (patch.userId != null && prev.userId != null && Number(patch.userId) !== Number(prev.userId)) {
      delete next.deviceKey;
      delete next.deviceId;
      delete next.deviceName;
    }
    writeSession(next);
    return next;
  }

  function clearDevice() {
    const cur = readSession();
    delete cur.deviceKey;
    delete cur.deviceId;
    delete cur.deviceName;
    writeSession(cur);
  }

  function clearSession() {
    writeSession(null);
  }

  function utf8BytesLength(str) {
    return new TextEncoder().encode(String(str ?? "")).length;
  }

  const EMAIL_LOCAL_RE = /^[A-Za-z0-9._+-]+$/;
  const EMAIL_DOMAIN_LABEL_RE = /^[A-Za-z0-9-]+$/;
  const EMAIL_TLD_RE = /^(?:[A-Za-z]{2,}|xn--[A-Za-z0-9-]{2,})$/;
  const PASSWORD_ALLOWED_RE = /^[A-Za-zА-Яа-яЁё0-9!#$%&'*+\-/=?^_`{|}~.]+$/;
  const PASSWORD_UPPER_RE = /[A-ZА-ЯЁ]/;
  const PASSWORD_LOWER_RE = /[a-zа-яё]/;
  const PASSWORD_DIGIT_RE = /[0-9]/;
  const PASSWORD_SPECIAL_RE = /[!#$%&'*+\-/=?^_`{|}~.]/;

  function validateEmail(rawValue) {
    const cleaned = String(rawValue ?? "").trim().toLowerCase();
    if (!cleaned) {
      return { ok: false, error: "Введите почту." };
    }
    if (cleaned.length > 255) {
      return { ok: false, error: "Почта слишком длинная (максимум 255 символов)." };
    }
    const parts = cleaned.split("@");
    if (parts.length !== 2) {
      return { ok: false, error: "Введите корректную почту, например name@domain.ru." };
    }
    const [local, domain] = parts;
    if (
      !local ||
      local.length > 64 ||
      !EMAIL_LOCAL_RE.test(local) ||
      local.startsWith(".") ||
      local.endsWith(".") ||
      local.includes("..")
    ) {
      return {
        ok: false,
        error: "Проверьте почту: допустимы латиница, цифры и . - _ + (например, name@domain.ru).",
      };
    }
    const labels = domain.split(".");
    if (
      labels.length < 2 ||
      labels.some((lbl) => !lbl || !EMAIL_DOMAIN_LABEL_RE.test(lbl) || lbl.startsWith("-") || lbl.endsWith("-")) ||
      !EMAIL_TLD_RE.test(labels[labels.length - 1])
    ) {
      return {
        ok: false,
        error: "Введите корректную почту, например name@domain.ru.",
      };
    }
    return { ok: true, value: cleaned };
  }

  const PASSWORD_REPEAT_RE = /(.)\1{3,}/;
  const PASSWORD_SEQUENCES = [
    "01234567890",
    "abcdefghijklmnopqrstuvwxyz",
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    "абвгдежзийклмнопрстуфхцчшщъыьэюя",
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
    "йцукенгшщзхъ",
    "фывапролджэ",
    "ячсмитьбю",
  ];
  const COMMON_WEAK_WORDS = new Set([
    "password", "passw0rd", "pass", "qwerty", "qazwsx", "admin",
    "administrator", "welcome", "letmein", "iloveyou", "monkey", "dragon",
    "master", "football", "baseball", "sunshine", "princess", "shadow",
    "superman", "michael", "charlie", "donald", "trustno1", "freedom",
    "whatever", "secret", "access", "login", "user", "root", "test", "demo",
    "oracle", "support", "manager", "company", "landscope", "ocenshik",
    "пароль", "йцукен", "фывапр", "ячсмит", "привет", "любовь", "солнце",
    "счастье", "дракон", "админ", "пользователь", "работа", "россия",
    "москва", "томск", "оценка", "оценщик", "parol", "privet", "lyubov",
    "rossiya", "moskva",
  ]);
  const LEET_MAP = { 0: "o", 1: "i", 3: "e", 4: "a", 5: "s", 7: "t", "@": "a", $: "s" };

  function hasWeakSequence(lowerPw) {
    if (lowerPw.length < 4) return false;
    for (const seq of PASSWORD_SEQUENCES) {
      const rev = [...seq].reverse().join("");
      for (let i = 0; i <= lowerPw.length - 4; i += 1) {
        const chunk = lowerPw.slice(i, i + 4);
        if (seq.includes(chunk) || rev.includes(chunk)) return true;
      }
    }
    return false;
  }

  function isDictionaryWeak(lowerPw) {
    const leet = [...lowerPw].map((ch) => LEET_MAP[ch] ?? ch).join("");
    const lettersOnly = leet.replace(/[^a-zа-яё]/g, "");
    if (COMMON_WEAK_WORDS.has(lettersOnly)) return true;
    for (const word of COMMON_WEAK_WORDS) {
      if (word.length >= 5 && (lowerPw.includes(word) || lettersOnly.includes(word))) {
        return true;
      }
    }
    return false;
  }

  function checkPasswordNotPersonal(lowerPw, context = {}) {
    const tokens = new Set();
    const email = typeof context.email === "string" ? context.email.trim().toLowerCase() : "";
    if (email.includes("@")) {
      const local = email.split("@", 1)[0];
      if (local.length >= 3) tokens.add(local);
      for (const part of local.split(/[._+\-]+/)) {
        if (part.length >= 3) tokens.add(part);
      }
    }
    const fullName = typeof context.fullName === "string" ? context.fullName.trim().toLowerCase() : "";
    if (fullName && fullName !== "user") {
      const compact = fullName.replace(/\s+/g, "");
      if (compact.length >= 3) tokens.add(compact);
      for (const part of fullName.split(/[\s!#%&'*+\-/=?^_`{|}~.,]+/)) {
        if (part.length >= 3) tokens.add(part);
      }
    }
    for (const tok of tokens) {
      if (lowerPw.includes(tok)) {
        return "Пароль не должен содержать ваш email или имя.";
      }
    }
    return null;
  }

  function validatePassword(rawValue, label = "Пароль", context = {}) {
    const value = String(rawValue ?? "");
    if (!value) {
      return {
        ok: false,
        error: label === "Пароль" ? "Введите пароль." : `Введите ${label.toLowerCase()}.`,
      };
    }
    if (!value.trim()) {
      return { ok: false, error: `${label} не может состоять из пробелов.` };
    }
    if (value.length < 8) {
      return { ok: false, error: `${label} должен быть не короче 8 символов.` };
    }
    if (utf8BytesLength(value) > 72) {
      return { ok: false, error: `${label} слишком длинный.` };
    }
    if (!PASSWORD_ALLOWED_RE.test(value)) {
      return { ok: false, error: `${label} содержит недопустимые символы или пробелы.` };
    }
    if (!PASSWORD_UPPER_RE.test(value)) {
      return { ok: false, error: "Добавьте хотя бы одну заглавную букву." };
    }
    if (!PASSWORD_LOWER_RE.test(value)) {
      return { ok: false, error: "Добавьте хотя бы одну строчную букву." };
    }
    if (!PASSWORD_DIGIT_RE.test(value)) {
      return { ok: false, error: "Добавьте хотя бы одну цифру." };
    }
    if (!PASSWORD_SPECIAL_RE.test(value)) {
      return { ok: false, error: "Добавьте хотя бы один спецсимвол (например: ! . # $ % & * - _)." };
    }
    const lowerPw = value.toLowerCase();
    if (PASSWORD_REPEAT_RE.test(lowerPw)) {
      return { ok: false, error: "Не используйте 4 и более одинаковых символов подряд." };
    }
    if (hasWeakSequence(lowerPw)) {
      return { ok: false, error: "Избегайте простых последовательностей вроде 1234, abcd или qwerty." };
    }
    if (isDictionaryWeak(lowerPw)) {
      return { ok: false, error: "Этот пароль слишком простой или словарный. Придумайте более надёжный." };
    }
    const personalErr = checkPasswordNotPersonal(lowerPw, context);
    if (personalErr) {
      return { ok: false, error: personalErr };
    }
    return { ok: true, value };
  }

  function translateValidationMessage(item) {
    const raw = String(item?.msg || "").replace(/^Value error,\s*/i, "").trim();
    if (!raw) return "";
    if (/[А-Яа-яЁё]/.test(raw)) return raw;
    const loc = Array.isArray(item?.loc) ? item.loc.map(String).join(".").toLowerCase() : "";
    if (loc.includes("email") && /email|pattern|valid/i.test(raw)) {
      return "Введите корректную почту, например name@domain.ru.";
    }
    if (loc.includes("fullname") || loc.includes("full_name")) {
      if (/pattern/i.test(raw)) return "Имя содержит недопустимые символы.";
      if (/at least 1/i.test(raw)) return "Имя не может быть пустым.";
      if (/at most 255/i.test(raw)) return "Имя не должно превышать 255 символов.";
    }
    if (/at least 6 character/i.test(raw)) {
      return "Пароль должен быть не короче 6 символов.";
    }
    if (/at most 72/i.test(raw)) {
      return "Пароль слишком длинный.";
    }
    if (/at most 255/i.test(raw)) {
      return "Слишком длинное значение (максимум 255 символов).";
    }
    if (/field required/i.test(raw)) {
      return "Заполните все обязательные поля.";
    }
    if (/valid string|input should be a valid string/i.test(raw)) {
      return "Заполните поле текстом.";
    }
    if (/valid email|email address/i.test(raw)) {
      return "Введите корректную почту, например name@domain.ru.";
    }
    return raw;
  }

  function extractErrorMessage(data, fallback = "Ошибка запроса к серверу.") {
    if (!data) return fallback;
    if (typeof data === "string") return data;
    if (typeof data.detail === "string" && data.detail.trim()) return data.detail;
    if (Array.isArray(data.detail) && data.detail.length) {
      const parts = data.detail.map(translateValidationMessage).filter(Boolean);
      if (parts.length) return [...new Set(parts)].join(" ");
    }
    if (typeof data.message === "string" && data.message.trim()) return data.message;
    if (typeof data.title === "string" && data.title.trim()) return data.title;
    return fallback;
  }

  function detectDeviceName() {
    const ua = navigator.userAgent || "";
    let browser = "Browser";
    if (ua.includes("Edg/")) browser = "Edge";
    else if (ua.includes("YaBrowser")) browser = "Yandex Browser";
    else if (ua.includes("OPR/") || ua.includes("Opera")) browser = "Opera";
    else if (ua.includes("Chrome/")) browser = "Chrome";
    else if (ua.includes("Firefox/")) browser = "Firefox";
    else if (ua.includes("Safari/")) browser = "Safari";

    let os = "Desktop";
    if (ua.includes("Windows")) os = "Windows";
    else if (ua.includes("Mac OS")) os = "macOS";
    else if (ua.includes("Android")) os = "Android";
    else if (ua.includes("iPhone") || ua.includes("iPad")) os = "iOS";
    else if (ua.includes("Linux")) os = "Linux";

    return `${browser} / ${os}`;
  }

  function safeNextUrl(raw) {
    if (!raw || typeof raw !== "string") return "/";
    if (!raw.startsWith("/") || raw.startsWith("//")) return "/";
    if (raw.startsWith("/login.html")) return "/";
    return raw;
  }

  function isAuthPage() {
    return (
      location.pathname === "/login.html" ||
      location.pathname.startsWith("/auth/link") ||
      location.pathname === "/corrections.html"
    );
  }

  function redirectToLogin() {
    if (redirectPending || isAuthPage()) return;
    redirectPending = true;
    const next = location.pathname + location.search + location.hash;
    location.replace("/login.html?next=" + encodeURIComponent(next));
  }

  function shouldAttachToken(pathname) {
    const publicPrefixes = [
      "/api/auth/login",
      "/api/auth/register",
      "/api/auth/links/",
      "/api/auth/logout",
      "/api/plans",
      "/api/health",
      "/api/billing/webhook/",
    ];
    return !publicPrefixes.some((p) => pathname.startsWith(p));
  }

  function shouldAttachDeviceKey(pathname) {
    const noDevicePrefixes = [
      "/api/auth/",
      "/api/devices",
      "/api/billing/",
      "/api/org",
      "/api/plans",
      "/api/health",
      "/api/corrections",
      "/api/exports/history",
      "/api/admin/",
    ];
    return !noDevicePrefixes.some((p) => pathname.startsWith(p));
  }

  function generateDeviceKey() {
    const bytes = new Uint8Array(18);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  async function ensureDeviceBound() {
    if (bindPromise) return bindPromise;
    bindPromise = (async () => {
      const session = readSession();
      if (!session.token) return { ok: false, unauthenticated: true };

      let listResp;
      try {
        listResp = await nativeFetch("/api/devices", {
          headers: { Authorization: "Bearer " + session.token },
          cache: "no-store",
        });
      } catch {
        return {
          ok: false,
          retryable: true,
          detail: "Нет связи с сервером. Проверьте подключение и повторите.",
        };
      }

      if (listResp.status === 401) {
        clearSession();
        return { ok: false, unauthenticated: true };
      }
      if (!listResp.ok) {
        return {
          ok: false,
          retryable: true,
          detail: "Сервер не отдал список устройств. Обновите страницу и попробуйте снова.",
        };
      }

      const listData = await listResp.json().catch(() => ({}));
      const devices = Array.isArray(listData.devices) ? listData.devices : [];
      const maxDevices = Number(listData.maxDevices || 2);

      if (
        session.deviceKey &&
        session.deviceId &&
        devices.some((d) => Number(d.id) === Number(session.deviceId) && d.isActive)
      ) {
        return { ok: true, deviceId: Number(session.deviceId), devices, maxDevices };
      }

      // Ключ устройства создаём ДО запроса и сохраняем: если привязка не удалась
      // (лимит, обрыв связи), повторный POST с тем же ключом сервер распознаёт как
      // то же самое устройство и не занимает новый слот.
      const deviceKey = String(session.deviceKey || "").trim() || generateDeviceKey();
      setSession({ deviceId: null, deviceName: null, deviceKey });

      let createResp;
      try {
        createResp = await nativeFetch("/api/devices", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: "Bearer " + session.token,
          },
          body: JSON.stringify({ deviceName: detectDeviceName(), deviceKey }),
        });
      } catch {
        return {
          ok: false,
          retryable: true,
          detail: "Нет связи с сервером. Проверьте подключение и повторите.",
        };
      }

      const createData = await createResp.json().catch(() => ({}));

      if (createResp.ok && createData.device) {
        setSession({
          deviceKey: createData.deviceKey || deviceKey,
          deviceId: createData.device.id,
          deviceName: createData.device.deviceName,
        });
        const nextDevices = devices.some((d) => Number(d.id) === Number(createData.device.id))
          ? devices
          : [...devices, createData.device];
        return {
          ok: true,
          deviceId: createData.device.id,
          device: createData.device,
          devices: nextDevices,
          maxDevices,
        };
      }

      if (createResp.status === 409) {
        return {
          ok: false,
          limitReached: true,
          devices,
          maxDevices,
          detail: extractErrorMessage(createData, "Достигнут лимит активных устройств."),
        };
      }

      return {
        ok: false,
        retryable: createResp.status >= 500,
        detail: extractErrorMessage(createData, "Не удалось привязать устройство."),
      };
    })().finally(() => {
      bindPromise = null;
    });
    return bindPromise;
  }

  function showDeviceLimitModal(devices, maxDevices, onBound) {
    const existing = document.getElementById("ls-device-limit-modal");
    if (existing) existing.remove();

    const onProfilePage = location.pathname === "/profile.html";
    const session = readSession();
    const currentId = Number(session.deviceId) || 0;

    const backdrop = document.createElement("div");
    backdrop.id = "ls-device-limit-modal";
    backdrop.className = "ls-modal-backdrop";
    backdrop.innerHTML = `
      <div class="ls-modal-card" role="dialog" aria-modal="true" aria-labelledby="ls-device-modal-title">
        <h3 id="ls-device-modal-title"></h3>
        <p class="ls-modal-desc">На аккаунте уже привязано максимум устройств. Отключите одно из них, чтобы продолжить на этом браузере.</p>
        <p id="ls-device-modal-error" class="ls-modal-error" hidden></p>
        <p class="ls-modal-empty" hidden>Список устройств пуст — возможно, их уже отключили. Нажмите «Обновить список».</p>
        <ul class="ls-device-list"></ul>
        <div class="ls-modal-actions">
          <button type="button" class="ls-btn-secondary" data-ls-refresh>Обновить список</button>
          <a href="/profile.html#security" class="ls-btn-secondary" data-ls-profile>Открыть кабинет</a>
          <button type="button" class="ls-btn-secondary" data-ls-close hidden>Закрыть</button>
          <button type="button" class="ls-btn-secondary" data-ls-logout>Выйти</button>
        </div>
      </div>
    `;

    const titleEl = backdrop.querySelector("#ls-device-modal-title");
    const list = backdrop.querySelector(".ls-device-list");
    const errEl = backdrop.querySelector("#ls-device-modal-error");
    const emptyEl = backdrop.querySelector(".ls-modal-empty");
    const refreshBtn = backdrop.querySelector("[data-ls-refresh]");
    const profileLink = backdrop.querySelector("[data-ls-profile]");
    const closeBtn = backdrop.querySelector("[data-ls-close]");
    let max = Number(maxDevices) || 2;

    if (onProfilePage) {
      // В кабинете уже есть ручное управление устройствами — ссылка на него бессмысленна.
      profileLink.hidden = true;
      closeBtn.hidden = false;
    }

    function close() {
      backdrop.remove();
      document.removeEventListener("keydown", onKeydown);
    }

    function onKeydown(event) {
      if (event.key === "Escape" && onProfilePage) close();
    }

    function setError(message) {
      errEl.textContent = message || "";
      errEl.hidden = !message;
    }

    function finish() {
      const done = typeof onBound === "function" ? onBound : () => location.reload();
      close();
      done();
    }

    function deviceRow(dev) {
      const isCurrent = Number(dev.id) === currentId;
      const li = document.createElement("li");
      li.className = "ls-device-item";
      if (isCurrent) li.classList.add("is-current");

      const info = document.createElement("div");
      const nameEl = document.createElement("strong");
      nameEl.textContent = dev.deviceName || "Устройство #" + dev.id;
      if (isCurrent) {
        const badge = document.createElement("span");
        badge.className = "ls-device-badge";
        badge.textContent = "это устройство";
        nameEl.append(" ", badge);
      }
      const metaEl = document.createElement("small");
      const seen = dev.lastSeenAt ? new Date(dev.lastSeenAt).toLocaleString("ru-RU") : "—";
      metaEl.textContent = `IP: ${dev.lastIp || "—"} · Активность: ${seen}`;
      info.append(nameEl, metaEl);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ls-btn-primary";
      btn.textContent = "Отключить и войти";
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        btn.textContent = "Отключаем…";
        setError("");
        try {
          const s = readSession();
          const del = await nativeFetch("/api/devices/" + dev.id, {
            method: "DELETE",
            headers: { Authorization: "Bearer " + s.token },
          });
          if (del.status === 404) {
            await refreshList();
            setError("Устройство уже отключено. Список обновлён — попробуйте снова.");
            return;
          }
          if (!del.ok) {
            const d = await del.json().catch(() => ({}));
            throw new Error(extractErrorMessage(d, "Не удалось отключить устройство."));
          }
          const bound = await ensureDeviceBound();
          if (bound.ok) {
            finish();
            return;
          }
          if (bound.limitReached) {
            await refreshList();
            setError("Слот снова заняли. Отключите другое устройство.");
            return;
          }
          throw new Error(bound.detail || "Не удалось привязать это устройство.");
        } catch (err) {
          setError(err.message || "Ошибка привязки устройства.");
        } finally {
          if (document.body.contains(btn)) {
            btn.disabled = false;
            btn.textContent = "Отключить и войти";
          }
        }
      });

      li.append(info, btn);
      return li;
    }

    function render(rows) {
      list.replaceChildren(...rows.map(deviceRow));
      titleEl.textContent = `Лимит активных устройств (${rows.length} из ${max})`;
      emptyEl.hidden = rows.length > 0;
    }

    async function refreshList() {
      refreshBtn.disabled = true;
      try {
        const s = readSession();
        const resp = await nativeFetch("/api/devices", {
          headers: { Authorization: "Bearer " + s.token },
          cache: "no-store",
        });
        if (!resp.ok) throw new Error("Не удалось обновить список устройств.");
        const data = await resp.json().catch(() => ({}));
        const rows = Array.isArray(data.devices) ? data.devices : [];
        max = Number(data.maxDevices || max);
        render(rows);
        setError("");
      } catch (err) {
        setError(err.message || "Не удалось обновить список устройств.");
      } finally {
        refreshBtn.disabled = false;
      }
    }

    refreshBtn.addEventListener("click", refreshList);
    closeBtn.addEventListener("click", close);
    backdrop.querySelector("[data-ls-logout]").addEventListener("click", () => {
      clearSession();
      close();
      location.replace("/login.html");
    });
    document.addEventListener("keydown", onKeydown);

    render(Array.isArray(devices) ? devices : []);
    document.body.append(backdrop);
    refreshBtn.focus({ preventScroll: true });
  }

  window.fetch = async function wrappedFetch(input, init = {}) {
    const rawUrl = input instanceof Request ? input.url : String(input);
    let urlObj;
    try {
      urlObj = new URL(rawUrl, location.origin);
    } catch {
      return nativeFetch(input, init);
    }

    if (urlObj.origin !== location.origin || !urlObj.pathname.startsWith("/api/")) {
      return nativeFetch(input, init);
    }

    const session = readSession();
    const headers = new Headers(input instanceof Request ? input.headers : undefined);
    if (init.headers) {
      new Headers(init.headers).forEach((v, k) => headers.set(k, v));
    }

    const hasExplicitAuth = headers.has("Authorization");
    if (!hasExplicitAuth && session.token && shouldAttachToken(urlObj.pathname)) {
      headers.set("Authorization", "Bearer " + session.token);
    }
    if (!hasExplicitAuth && session.deviceKey && shouldAttachDeviceKey(urlObj.pathname) && !headers.has("X-Device-Key")) {
      headers.set("X-Device-Key", session.deviceKey);
    }

    const nextInit = { ...init, headers };
    const response = await nativeFetch(input instanceof Request ? new Request(input, nextInit) : rawUrl, init instanceof Request ? undefined : nextInit);

    if (response.status === 401 && !hasExplicitAuth && shouldAttachToken(urlObj.pathname)) {
      const cloned = response.clone();
      const payload = await cloned.json().catch(() => ({}));
      const detail = extractErrorMessage(payload, "");
      const deviceIssue = /устройств|X-Device-Key|deviceToken/i.test(detail);

      if (deviceIssue && !(input instanceof Request) && rebindDepth < 1) {
        // Устройство отключили или ключ потерялся: один раз перепривязываемся
        // и повторяем запрос, чтобы страница не осталась с пустыми данными.
        clearDevice();
        rebindDepth += 1;
        try {
          const bound = await ensureDeviceBound();
          if (bound.ok) {
            const retrySession = readSession();
            const retryHeaders = new Headers(headers);
            retryHeaders.delete("X-Device-Key");
            if (retrySession.token) retryHeaders.set("Authorization", "Bearer " + retrySession.token);
            if (retrySession.deviceKey) retryHeaders.set("X-Device-Key", retrySession.deviceKey);
            return await nativeFetch(rawUrl, { ...init, headers: retryHeaders });
          }
          if (bound.limitReached) {
            showDeviceLimitModal(bound.devices, bound.maxDevices);
          } else if (bound.unauthenticated) {
            clearSession();
            redirectToLogin();
          }
        } finally {
          rebindDepth -= 1;
        }
      } else if (/токен|авторизац|Пользователь не найден/i.test(detail) || !session.token) {
        clearSession();
        redirectToLogin();
      }
    }

    return response;
  };

  window.LandScopeAuth = {
    STORAGE_KEY,
    nativeFetch,
    getSession,
    setSession,
    clearSession,
    clearDevice,
    utf8BytesLength,
    validateEmail,
    validatePassword,
    extractErrorMessage,
    detectDeviceName,
    safeNextUrl,
    redirectToLogin,
    ensureDeviceBound,
    showDeviceLimitModal,
  };
})();