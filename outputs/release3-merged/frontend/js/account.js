if (!document.querySelector("link[data-account-style]")) {
  const style = document.createElement("link");
  style.rel = "stylesheet";
  style.href = "/css/account-controls.css?v=5";
  style.dataset.accountStyle = "";
  document.head.append(style);
}

(async () => {
  const auth = window.LandScopeAuth;
  if (!auth) return;

  const session = auth.getSession();
  if (!session.token) {
    auth.redirectToLogin();
    return;
  }

  const user = { id: session.userId, email: session.email || "", fullName: session.fullName || "" };

  // Убираем возможную заглушку профиля из старой вёрстки
  document.querySelectorAll(".header-actions .profile").forEach((el) => el.remove());

  const header = document.querySelector(".header-inner");
  if (header) {
    header.querySelectorAll(".header-profile-link,.account-controls").forEach(el => el.remove());
    const profileKey = "landscope-profile:" + user.id;
    let savedName = "";
    try {
      const saved = JSON.parse(localStorage.getItem(profileKey) || "null");
      if (saved && typeof saved.name === "string") savedName = saved.name.trim();
    } catch {}

    const displayName =
      savedName ||
      (user.fullName && user.fullName !== "user" ? user.fullName : user.email.split("@")[0]) || "Личный кабинет";

    const group = document.createElement("div");
    group.className = "account-controls";
    group.setAttribute("aria-label", "Аккаунт и оформление");

    const avatar = document.createElement("a");
    avatar.href = "/profile.html";
    avatar.className = "account-avatar";
    avatar.setAttribute("aria-label", "Открыть личный кабинет");
    avatar.textContent = displayName.slice(0, 1).toUpperCase();

    const label = document.createElement("a");
    label.href = "/profile.html";
    label.title = "Открыть личный кабинет (" + user.email + ")";
    label.className = "account-name";
    label.textContent = displayName;

    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Выйти";
    button.className = "button outline account-logout";

    group.append(avatar, label);
    const themeEl = document.getElementById("theme") || document.getElementById("themeButton");
    const oldActions = themeEl?.closest(".header-actions");
    if (themeEl) group.append(themeEl);
    if (oldActions && !oldActions.children.length) oldActions.remove();

    group.append(button);
    header.append(group);

    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await fetch("/api/auth/logout", { method: "POST" });
      } catch {}
      auth.clearSession();
      location.replace("/login.html");
    });
  }

  const response = await fetch("/api/auth/me", { cache: "no-store" }).catch(() => null);
  if (response?.status === 401) {
    auth.clearSession();
    auth.redirectToLogin();
    return;
  }
  if (!response?.ok) return;
  const payload = await response.json();
  const verifiedUser = payload.user || user;
  const devices = Array.isArray(payload.devices) ? payload.devices : [];
  auth.setSession({ userId: verifiedUser.id, email: verifiedUser.email, fullName: verifiedUser.fullName });
  // Проверяем привязку текущего браузера к активному устройству
  const curSession = auth.getSession();
  const deviceStillActive =
    curSession.deviceKey &&
    curSession.deviceId &&
    devices.some((d) => d.id === Number(curSession.deviceId) && d.isActive);

  if (!deviceStillActive) {
    const bound = await auth.ensureDeviceBound();
    if (bound.ok) {
      // Если ключевые данные ещё не загрузились из-за 401 до привязки — мягко перезагрузим страницу
      if (curSession.deviceKey !== auth.getSession().deviceKey) {
        location.reload();
        return;
      }
    } else if (bound.limitReached) {
      auth.showDeviceLimitModal(bound.devices, bound.maxDevices, () => location.reload());
    }
  }
})().catch(() => {});

window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});

const stickyHeader = document.querySelector("body > .header, body > .site-header");
if (stickyHeader) {
  const measureHeader = () =>
    document.documentElement.style.setProperty(
      "--site-header-height",
      stickyHeader.getBoundingClientRect().height + "px",
    );
  new ResizeObserver(measureHeader).observe(stickyHeader);
  measureHeader();
}
