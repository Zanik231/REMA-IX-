(() => {
  "use strict";

  const STORAGE_KEY = "landscope-auth-v1";
  const nativeFetch = window.fetch.bind(window);
  let bindPromise = null;
  let redirectPending = false;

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

  function extractErrorMessage(data, fallback = "Ошибка запроса к серверу.") {
    if (!data) return fallback;
    if (typeof data === "string") return data;
    if (typeof data.detail === "string" && data.detail.trim()) return data.detail;
    if (Array.isArray(data.detail) && data.detail.length) {
      const parts = data.detail
        .map((item) => {
          const msg = String(item?.msg || "").replace(/^Value error,\s*/i, "").trim();
          return msg;
        })
        .filter(Boolean);
      if (parts.length) return parts.join(" ");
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

  async function ensureDeviceBound() {
    if (bindPromise) return bindPromise;
    bindPromise = (async () => {
      const s = readSession();
      if (!s.token) return { ok: false, unauthenticated: true };

      const listResp = await nativeFetch("/api/devices", {
        headers: { Authorization: "Bearer " + s.token },
        cache: "no-store",
      });
      if (listResp.status === 401) {
        clearSession();
        return { ok: false, unauthenticated: true };
      }
      const listData = await listResp.json().catch(() => ({}));
      const devices = Array.isArray(listData.devices) ? listData.devices : [];
      const maxDevices = Number(listData.maxDevices || 2);

      if (s.deviceKey && s.deviceId && devices.some((d) => d.id === Number(s.deviceId) && d.isActive)) {
        return { ok: true, deviceId: Number(s.deviceId), devices, maxDevices };
      }

      if (s.deviceKey || s.deviceId) clearDevice();

      const createResp = await nativeFetch("/api/devices", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer " + s.token,
        },
        body: JSON.stringify({ deviceName: detectDeviceName() }),
      });
      const createData = await createResp.json().catch(() => ({}));

      if (createResp.ok && createData.deviceKey && createData.device) {
        setSession({
          deviceKey: createData.deviceKey,
          deviceId: createData.device.id,
          deviceName: createData.device.deviceName,
        });
        return {
          ok: true,
          deviceId: createData.device.id,
          device: createData.device,
          devices: [...devices, createData.device],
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

    const backdrop = document.createElement("div");
    backdrop.id = "ls-device-limit-modal";
    backdrop.className = "ls-modal-backdrop";
    backdrop.innerHTML = `
      <div class="ls-modal-card" role="dialog" aria-modal="true" aria-labelledby="ls-device-modal-title">
        <h3 id="ls-device-modal-title">Лимит активных устройств (${devices.length} из ${maxDevices})</h3>
        <p class="ls-modal-desc">На аккаунте уже привязано максимум устройств. Отключите одно из них, чтобы продолжить на этом браузере.</p>
        <p id="ls-device-modal-error" class="ls-modal-error" hidden></p>
        <ul class="ls-device-list"></ul>
        <div class="ls-modal-actions">
          <a href="/profile.html#security" class="ls-btn-secondary">Открыть кабинет</a>
          <button type="button" class="ls-btn-secondary" data-ls-logout>Выйти</button>
        </div>
      </div>
    `;

    const list = backdrop.querySelector(".ls-device-list");
    const errEl = backdrop.querySelector("#ls-device-modal-error");

    for (const dev of devices) {
      const li = document.createElement("li");
      li.className = "ls-device-item";
      const seen = dev.lastSeenAt ? new Date(dev.lastSeenAt).toLocaleString("ru-RU") : "—";
      const info = document.createElement("div");
      const nameEl = document.createElement("strong");
      nameEl.textContent = dev.deviceName || "Устройство #" + dev.id;
      const metaEl = document.createElement("small");
      metaEl.textContent = `IP: ${dev.lastIp || "—"} · Активность: ${seen}`;
      info.append(nameEl, metaEl);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ls-btn-primary";
      btn.textContent = "Отключить и войти";
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        errEl.hidden = true;
        try {
          const s = readSession();
          const del = await nativeFetch("/api/devices/" + dev.id, {
            method: "DELETE",
            headers: { Authorization: "Bearer " + s.token },
          });
          if (!del.ok) {
            const d = await del.json().catch(() => ({}));
            throw new Error(extractErrorMessage(d, "Не удалось отключить устройство."));
          }
          const bound = await ensureDeviceBound();
          if (bound.ok) {
            backdrop.remove();
            if (typeof onBound === "function") onBound(bound);
            return;
          }
          throw new Error(bound.detail || "Не удалось привязать новое устройство.");
        } catch (err) {
          errEl.textContent = err.message || "Ошибка привязки устройства.";
          errEl.hidden = false;
          btn.disabled = false;
        }
      });
      li.append(info, btn);
      list.append(li);
    }

    backdrop.querySelector("[data-ls-logout]").addEventListener("click", () => {
      clearSession();
      backdrop.remove();
      location.replace("/login.html");
    });

    document.body.append(backdrop);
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
      if (/устройств|X-Device-Key|deviceToken/i.test(detail)) {
        clearDevice();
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
    extractErrorMessage,
    detectDeviceName,
    safeNextUrl,
    redirectToLogin,
    ensureDeviceBound,
    showDeviceLimitModal,
  };
})();