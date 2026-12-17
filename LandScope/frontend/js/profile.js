(async () => {
  "use strict";

  const auth = window.LandScopeAuth;
  const byId = (id) => document.getElementById(id);

  if (!auth.getSession().token) {
    auth.redirectToLogin();
    return;
  }

  const response = await fetch("/api/auth/me", { cache: "no-store" });
  if (response.status === 401) {
    auth.clearSession();
    auth.redirectToLogin();
    return;
  }
  if (!response.ok) throw Error("Не удалось загрузить аккаунт. Обновите страницу.");

  const mePayload = await response.json();
  const user = mePayload.user;
  auth.setSession({ userId: user.id, email: user.email, fullName: user.fullName });

  const key = "landscope-profile:" + user.id;
  let data = { name: "" };
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (saved && typeof saved === "object") data = saved;
  } catch {}
  function persist() {
    localStorage.setItem(key, JSON.stringify(data));
  }

  function renderIdentity() {
    const fallbackName =
      user.fullName && user.fullName !== "user" ? user.fullName : user.email.split("@")[0];
    const name = typeof data.name === "string" && data.name.trim() ? data.name : fallbackName;
    byId("display-name").textContent = name;
    byId("profile-avatar").textContent = name.slice(0, 1).toUpperCase();
  }

  byId("account-email").textContent = user.email;
  byId("profile-email").value = user.email;
  byId("profile-name").value =
    typeof data.name === "string" && data.name.trim()
      ? data.name
      : user.fullName && user.fullName !== "user"
        ? user.fullName
        : "";

  const verifiedBadge = byId("email-verified-badge");
  const verifyBtn = byId("verify-email-btn");
  if (user.emailVerified) {
    verifiedBadge.textContent = "Email подтверждён";
    verifyBtn.hidden = true;
  } else {
    verifiedBadge.textContent = "Email не подтверждён";
    verifyBtn.hidden = false;
    verifyBtn.addEventListener("click", async () => {
      verifyBtn.disabled = true;
      try {
        const r = await fetch("/api/auth/links/request", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: user.email, purpose: "verify_email" }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw Error(auth.extractErrorMessage(d, "Ошибка отправки ссылки."));
        verifyBtn.textContent = "Ссылка отправлена";
        if (d.link?.devLink) {
          byId("verify-email-dev-link").href = d.link.devLink;
          byId("verify-email-dev").hidden = false;
        }
      } catch (e) {
        verifiedBadge.textContent = e.message || "Ошибка";
        verifyBtn.disabled = false;
      }
    });
  }

  byId("profile-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    const previous = data.name;
    data.name = byId("profile-name").value.trim();
    try {
      persist();
      renderIdentity();
      byId("save-status").textContent = "Сохранено";
    } catch {
      data.name = previous;
      byId("save-status").textContent = "Не удалось сохранить настройки в браузере.";
    }
  });

  // Загружаем тарифы с бэкенда
  const plansCatalog = {
    solo: { name: "Соло", 1: { code: "solo", price: 4990 }, 6: { code: "solo_6m", price: 26347 }, 12: { code: "solo_12m", price: 44910 } },
    team: { name: "Команда", 1: { code: "team_3", price: 6990 }, 6: { code: "team_3_6m", price: 36907 }, 12: { code: "team_3_12m", price: 62910 } },
    unlimited: { name: "Безлимит", 1: { code: "unlimited", price: 11990 }, 6: { code: "unlimited_6m", price: 63307 }, 12: { code: "unlimited_12m", price: 107910 } },
  };
  let singleExportPlan = { code: "single_export", priceRub: 490 };

  try {
    const pResp = await fetch("/api/plans", { cache: "no-store" });
    if (pResp.ok) {
      const pData = await pResp.json();
      for (const p of pData.plans || []) {
        if (p.code === "single_export") singleExportPlan = p;
        const uiTier = p.tier === "team_3" ? "team" : p.tier;
        if (plansCatalog[uiTier] && p.billingMonths) {
          plansCatalog[uiTier][p.billingMonths] = {
            code: p.code,
            price: p.priceRub,
            perMonth: p.pricePerMonthRub,
            discount: p.discountPercent,
          };
        }
      }
    }
  } catch {}

  const planInputs = [...document.querySelectorAll('[name="plan"]')];
  document.querySelectorAll(".subscription-plan,.subscription-period label").forEach((label) => {
    const input = label.querySelector("input");
    label.addEventListener("click", (event) => {
      if (event.target === input) return;
      event.preventDefault();
      input.focus({ preventScroll: true });
      input.checked = input.type === "checkbox" ? !input.checked : true;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
  });

  function selection() {
    return {
      plan: document.querySelector('[name="plan"]:checked')?.value || null,
      months: Number(document.querySelector('[name="period"]:checked').value),
    };
  }

  function subscriptionNotice(title, message, error = false) {
    const box = byId("subscription-status");
    if (box.parentElement !== document.body) document.body.append(box);
    box.replaceChildren();
    box.hidden = !title;
    box.classList.toggle("is-error", error);
    if (!title) return;
    const icon = document.createElement("span");
    icon.className = "subscription-notice-icon";
    icon.textContent = error ? "!" : "✓";
    icon.setAttribute("aria-hidden", "true");
    const copy = document.createElement("div");
    const heading = document.createElement("strong");
    heading.textContent = title;
    const description = document.createElement("p");
    description.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "subscription-notice-close";
    close.textContent = "×";
    close.setAttribute("aria-label", "Закрыть уведомление");
    close.addEventListener("click", () => {
      box.hidden = true;
    });
    copy.append(heading, description);
    box.append(icon, copy, close);
  }

  function updatePlanCardPrices(months) {
    for (const input of planInputs) {
      const card = input.closest(".subscription-plan");
      const entry = plansCatalog[input.value]?.[months];
      const priceEl = card?.querySelector(".plan-price");
      if (entry && priceEl) {
        const perMo = entry.perMonth || Math.round(entry.price / months);
        priceEl.innerHTML = `${perMo.toLocaleString("ru-RU")} <small>₽ / мес.${entry.discount ? ` · скидка ${entry.discount}%` : ""}</small>`;
      }
    }
  }

  function renderSubscription() {
    const { plan, months } = selection();
    updatePlanCardPrices(months);
    if (plan && plansCatalog[plan]?.[months]) {
      const entry = plansCatalog[plan][months];
      const mLabel = months === 1 ? "1 месяц" : months === 6 ? "6 месяцев" : "12 месяцев";
      byId("subscription-total").textContent =
        `${plansCatalog[plan].name} · ${mLabel} · ${entry.price.toLocaleString("ru-RU")} ₽`;
      byId("subscription-note").textContent =
        entry.discount
          ? `Выгода ${entry.discount}% (${(entry.perMonth || Math.round(entry.price / months)).toLocaleString("ru-RU")} ₽/мес.)`
          : "Оплата за 1 месяц (СБП QR / ЮKassa)";
    } else {
      byId("subscription-total").textContent = "Тариф не выбран";
      byId("subscription-note").textContent = "Выберите подходящий тариф для оформления заказа.";
    }
  }

  planInputs.forEach((input) =>
    input.addEventListener("change", () => {
      if (input.checked)
        planInputs.forEach((other) => {
          if (other !== input) other.checked = false;
        });
      renderSubscription();
    }),
  );
  document.querySelectorAll('[name="period"]').forEach((input) => input.addEventListener("change", renderSubscription));

  const ORDER_STATUS_LABELS = {
    pending: "Ожидает оплаты",
    awaiting_confirm: "Заявка в работе",
    paid: "Оплачен",
    cancelled: "Отменён",
  };

  function orderActionLabel(status) {
    if (status === "pending") return "Я оплатил";
    if (status === "awaiting_confirm") return "Заявка в работе";
    if (status === "paid") return "Оплачен";
    if (status === "cancelled") return "Отменён";
    return ORDER_STATUS_LABELS[status] || status;
  }

  function renderActiveOrder(order) {
    const panel = byId("active-order-panel");
    if (!panel) return;
    if (!order) {
      panel.hidden = true;
      panel.replaceChildren();
      return;
    }

    panel.hidden = false;
    panel.replaceChildren();

    const head = document.createElement("div");
    head.className = "order-payment-head";
    const title = document.createElement("strong");
    title.textContent = `Заказ ${order.paymentCode} · ${order.planName || order.planCode}`;
    const amount = document.createElement("span");
    amount.textContent = `${Number(order.amountRub).toLocaleString("ru-RU")} ₽`;
    head.append(title, amount);

    const hint = document.createElement("p");
    hint.className = "profile-muted order-payment-hint";
    if (order.status === "pending") {
      hint.append("При переводе укажите в комментарии код платежа ");
      const codeEl = document.createElement("code");
      codeEl.textContent = order.paymentCode;
      hint.append(codeEl, ", затем нажмите «Я оплатил».");
    } else if (order.status === "awaiting_confirm") {
      hint.textContent = `Заявка с кодом ${order.paymentCode} принята и находится в работе. Доступ активируется после подтверждения оплаты.`;
    } else if (order.status === "paid") {
      hint.textContent = "Оплата подтверждена, тариф активен.";
    } else {
      hint.textContent = "Заказ отменён.";
    }

    const actions = document.createElement("div");
    actions.className = "order-payment-actions";

    if (order.status === "pending") {
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "profile-secondary-btn";
      copyBtn.textContent = "Копировать код";
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(order.paymentCode);
          copyBtn.textContent = "Скопировано ✓";
          setTimeout(() => { copyBtn.textContent = "Копировать код"; }, 2000);
        } catch {
          copyBtn.textContent = order.paymentCode;
        }
      });
      actions.append(copyBtn);
    }

    if (order.confirmationUrl && order.status === "pending") {
      const ykLink = document.createElement("a");
      ykLink.className = "profile-primary";
      ykLink.href = order.confirmationUrl;
      ykLink.target = "_blank";
      ykLink.rel = "noopener noreferrer";
      ykLink.textContent = "Оплатить онлайн ↗";
      actions.append(ykLink);
    }

    const markBtn = document.createElement("button");
    markBtn.type = "button";
    markBtn.id = "mark-paid-btn";
    markBtn.className = order.status === "pending" ? "profile-primary" : "profile-secondary-btn is-in-progress";
    markBtn.disabled = order.status !== "pending";
    markBtn.textContent = orderActionLabel(order.status);

    if (order.status === "pending") {
      markBtn.addEventListener("click", async () => {
        markBtn.disabled = true;
        try {
          const r = await fetch(`/api/billing/orders/${encodeURIComponent(order.orderUid)}/mark-paid`, { method: "POST" });
          const d = await r.json().catch(() => ({}));
          if (!r.ok) throw Error(auth.extractErrorMessage(d, "Не удалось отправить заявку."));
          subscriptionNotice("Заявка в работе", d.message || "Отметка об оплате принята. Ожидайте подтверждения.");
          order.status = d.status || "awaiting_confirm";
          renderActiveOrder(order);
          await loadOrders();
        } catch (err) {
          subscriptionNotice("Ошибка", err.message, true);
          markBtn.disabled = false;
        }
      });
    }

    actions.append(markBtn);
    panel.append(head, hint, actions);
  }

  async function createOrder(planCode) {
    try {
      const resp = await fetch("/api/billing/orders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ planCode }),
      });
      const order = await resp.json().catch(() => ({}));
      if (!resp.ok) throw Error(auth.extractErrorMessage(order, "Не удалось создать заказ."));
      renderActiveOrder(order);
      subscriptionNotice(
        "Заказ сформирован",
        `Код платежа ${order.paymentCode} на сумму ${Number(order.amountRub).toLocaleString("ru-RU")} ₽. После оплаты нажмите «Я оплатил».`,
      );
      await loadOrders();
    } catch (err) {
      subscriptionNotice("Ошибка оформления", err.message || "Попробуйте позже.", true);
    }
  }

  byId("save-subscription")?.addEventListener("click", async () => {
    const { plan, months } = selection();
    const entry = plan ? plansCatalog[plan]?.[months] : null;
    if (!entry) {
      subscriptionNotice("Выберите тариф", "Отметьте Соло, Команда или Безлимит.", true);
      return;
    }
    await createOrder(entry.code);
  });

  byId("buy-single-export")?.addEventListener("click", async () => {
    await createOrder(singleExportPlan.code || "single_export");
  });

  async function loadOrders() {
    const panel = byId("orders-history-panel");
    if (!panel) return;
    try {
      const r = await fetch("/api/billing/orders", { cache: "no-store" });
      if (!r.ok) return;
      const d = await r.json();
      const orders = d.orders || [];
      const activeOpen = orders.find((o) => o.status === "pending" || o.status === "awaiting_confirm");
      if (activeOpen) {
        renderActiveOrder(activeOpen);
      }
      if (!orders.length) {
        panel.hidden = true;
        return;
      }
      panel.hidden = false;
      panel.replaceChildren();
      const heading = document.createElement("h4");
      heading.textContent = "Мои заказы";
      panel.append(heading);

      for (const o of orders.slice(0, 6)) {
        const row = document.createElement("div");
        row.className = "order-history-row";

        const left = document.createElement("div");
        const strong = document.createElement("strong");
        strong.textContent = o.paymentCode;
        const small = document.createElement("small");
        small.textContent = new Date(o.createdAt).toLocaleString("ru-RU");
        left.append(strong, ` · ${o.planName || o.planCode} (${Number(o.amountRub).toLocaleString("ru-RU")} ₽)`, small);

        const right = document.createElement("div");
        right.className = "order-history-right";
        const badge = document.createElement("span");
        badge.className = "profile-badge";
        badge.textContent = ORDER_STATUS_LABELS[o.status] || o.status;
        right.append(badge);

        if (o.status === "pending") {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "profile-secondary-btn";
          btn.textContent = "Я оплатил";
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            const mr = await fetch(`/api/billing/orders/${encodeURIComponent(o.orderUid)}/mark-paid`, { method: "POST" });
            const md = await mr.json().catch(() => ({}));
            if (mr.ok) {
              subscriptionNotice("Заявка в работе", md.message || "Отметка об оплате принята.");
              await loadOrders();
            } else {
              subscriptionNotice("Ошибка", auth.extractErrorMessage(md), true);
              btn.disabled = false;
            }
          });
          right.append(btn);
        }

        row.append(left, right);
        panel.append(row);
      }
    } catch {}
  }
  function renderQuotaSummary() {
    const sub = mePayload.activeSubscription;
    const subText = sub
      ? `Активная подписка: ${sub.plan_name || sub.plan_code} до ${sub.ends_at ? new Date(sub.ends_at).toLocaleDateString("ru-RU") : "без срока"}. `
      : "Активной подписки нет. ";
    byId("quota-summary-title").textContent =
      `Демо-выгрузок: ${user.demoExportsLeft} · Оплаченных: ${user.paidExportsLeft}`;
    byId("quota-summary-desc").textContent =
      subText + "Подписка снимает лимит выгрузок на выбранный срок.";
  }

  // Команда / Организация
  async function loadOrg() {
    const r = await fetch("/api/org", { cache: "no-store" });
    if (!r.ok) {
      byId("org-sub-info").textContent = "Не удалось загрузить данные организации.";
      return;
    }
    const orgData = await r.json();
    const org = orgData.organization;
    const sub = orgData.activeSubscription;
    const members = orgData.members || [];
    const maxUsersText = orgData.maxUsers == null ? "∞" : orgData.maxUsers;

    byId("org-title").textContent = org.name || "Моя организация";
    byId("org-seats-badge").textContent = `Участников: ${orgData.membersCount} / ${maxUsersText}`;
    byId("org-sub-info").textContent = sub
      ? `Тариф организации: ${sub.planName} (до ${new Date(sub.endsAt).toLocaleDateString("ru-RU")}). Ваша роль: ${org.myRole === "owner" ? "владелец" : "участник"}.`
      : "Командная подписка не активна (макс. 1 пользователь). Оформите «Команда» или «Безлимит», чтобы приглашать коллег.";

    const canInvite =
      org.myRole === "owner" &&
      sub &&
      (sub.planCode.startsWith("team_3") || sub.planCode.startsWith("unlimited"));
    byId("org-invite-form").hidden = !canInvite;

    const listEl = byId("org-members-list");
    listEl.replaceChildren();
    for (const m of members) {
      const row = document.createElement("div");
      row.className = "team-member-row";
      const info = document.createElement("div");
      const nameStrong = document.createElement("strong");
      nameStrong.textContent = (m.fullName && m.fullName !== "user" ? m.fullName : m.email) + (m.role === "owner" ? " (владелец)" : "");
      const emailSmall = document.createElement("small");
      emailSmall.textContent = m.email;
      info.append(nameStrong, emailSmall);
      row.append(info);

      if (org.myRole === "owner" && m.role !== "owner") {
        const kick = document.createElement("button");
        kick.type = "button";
        kick.className = "profile-secondary-btn";
        kick.textContent = "Удалить";
        kick.addEventListener("click", async () => {
          kick.disabled = true;
          const kr = await fetch(`/api/org/members/${m.userId}`, { method: "DELETE" });
          if (kr.ok) await loadOrg();
          else kick.disabled = false;
        });
        row.append(kick);
      }
      listEl.append(row);
    }
  }

  byId("org-invite-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const status = byId("org-invite-status");
    const email = byId("org-invite-email").value.trim();
    const btn = event.currentTarget.querySelector("button[type=submit]");
    btn.disabled = true;
    status.textContent = "Отправляем приглашение…";
    try {
      const r = await fetch("/api/org/invite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw Error(auth.extractErrorMessage(d, "Не удалось отправить приглашение."));
      status.textContent = `Приглашение отправлено на ${d.email}.`;
      byId("org-invite-email").value = "";
      if (d.devLink) {
        byId("org-invite-dev-link").href = d.devLink;
        byId("org-invite-dev-token").textContent = d.devToken || "";
        byId("org-invite-dev").hidden = false;
      }
    } catch (e) {
      status.textContent = e.message;
    } finally {
      btn.disabled = false;
    }
  });

  byId("org-accept-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const status = byId("org-accept-status");
    let raw = byId("org-accept-token").value.trim();
    if (!raw) return;
    if (raw.includes("token=")) {
      try {
        raw = new URL(raw).searchParams.get("token") || raw;
      } catch {}
    }
    const r = await fetch("/api/org/invite/accept", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: raw }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok) {
      status.textContent = "Вы присоединились к организации.";
      byId("org-accept-token").value = "";
      await loadOrg();
    } else {
      status.textContent = auth.extractErrorMessage(d, "Не удалось принять приглашение.");
    }
  });

  // Устройства
  async function loadDevices() {
    const listEl = byId("devices-list");
    const statusEl = byId("devices-status");
    const bindBtn = byId("bind-current-device-btn");
    const r = await fetch("/api/devices", { cache: "no-store" });
    if (!r.ok) {
      statusEl.textContent = "Не удалось загрузить список устройств.";
      return;
    }
    const d = await r.json();
    const devs = d.devices || [];
    const maxDevs = d.maxDevices || 2;
    const curId = Number(auth.getSession().deviceId || 0);
    const curBound = curId && devs.some((x) => x.id === curId && x.isActive);

    byId("devices-count").textContent = `${devs.length}/${maxDevs}`;
    bindBtn.hidden = Boolean(curBound);
    statusEl.textContent = curBound
      ? "Текущий браузер привязан и готов к выгрузкам."
      : "Этот браузер ещё не привязан (или был отключён).";

    listEl.replaceChildren();
    for (const dev of devs) {
      const row = document.createElement("div");
      row.className = "device-row";
      const isCurrent = dev.id === curId;
      const info = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = (dev.deviceName || "Устройство #" + dev.id) + (isCurrent ? " · этот браузер" : "");
      const meta = document.createElement("small");
      meta.textContent = `IP: ${dev.lastIp || "—"} · ${dev.lastSeenAt ? new Date(dev.lastSeenAt).toLocaleString("ru-RU") : ""}`;
      info.append(title, meta);

      const del = document.createElement("button");
      del.type = "button";
      del.className = "profile-secondary-btn";
      del.textContent = "Отключить";
      del.addEventListener("click", async () => {
        del.disabled = true;
        const dr = await fetch(`/api/devices/${dev.id}`, { method: "DELETE" });
        if (dr.ok) {
          if (isCurrent) auth.clearDevice();
          await loadDevices();
        } else {
          del.disabled = false;
        }
      });
      row.append(info, del);
      listEl.append(row);
    }
  }

  byId("bind-current-device-btn")?.addEventListener("click", async () => {
    const btn = byId("bind-current-device-btn");
    btn.disabled = true;
    const bound = await auth.ensureDeviceBound();
    if (bound.ok) {
      await loadDevices();
    } else if (bound.limitReached) {
      byId("devices-status").textContent = bound.detail;
    } else {
      byId("devices-status").textContent = bound.detail || "Не удалось привязать устройство.";
    }
    btn.disabled = false;
  });

  // История выгрузок
  async function loadExportsHistory() {
    const box = byId("exports-history-list");
    const r = await fetch("/api/exports/history", { cache: "no-store" });
    if (!r.ok) {
      box.textContent = "Не удалось загрузить историю выгрузок.";
      return;
    }
    const d = await r.json();
    const items = d.history || [];
    if (!items.length) {
      box.innerHTML = '<p class="profile-muted">Выгрузок пока не было.</p>';
      return;
    }
    box.innerHTML = items.slice(0, 10).map((item) => `
      <div class="export-history-row">
        <span>${item.exportType === "catalog_xlsx" ? "Каталог (XLSX)" : "Отчёт (CSV)"} · ${item.rowsCount} строк (${item.chargeSource})</span>
        <small>${new Date(item.createdAt).toLocaleString("ru-RU")}</small>
      </div>
    `).join("");
  }

  // Пароль
  document.querySelectorAll("[data-password-toggle]").forEach((button) => {
    const originalLabel = button.getAttribute("aria-label");
    button.addEventListener("click", () => {
      const input = byId(button.dataset.passwordToggle);
      const visible = input.type === "password";
      input.type = visible ? "text" : "password";
      button.setAttribute("aria-pressed", String(visible));
      button.setAttribute("aria-label", visible ? originalLabel.replace("Показать", "Скрыть") : originalLabel);
    });
  });

  byId("password-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("[type=submit]");
    const values = Object.fromEntries(new FormData(form));
    const status = byId("password-status");

    if (values.newPassword.length < 6 || auth.utf8BytesLength(values.newPassword) > 72 || !values.newPassword.trim()) {
      status.textContent = "Новый пароль должен быть от 6 символов и не более 72 байт UTF-8.";
      return;
    }
    if (values.newPassword !== values.passwordConfirmation) {
      status.textContent = "Новые пароли не совпадают.";
      return;
    }

    button.disabled = true;
    status.textContent = "Меняем пароль…";
    try {
      const result = await fetch("/api/auth/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          currentPassword: values.currentPassword,
          newPassword: values.newPassword,
        }),
      });
      const payload = await result.json().catch(() => ({}));
      if (!result.ok) throw Error(auth.extractErrorMessage(payload, "Не удалось изменить пароль."));
      form.reset();
      status.textContent = payload.message || "Пароль успешно изменён.";
    } catch (error) {
      status.textContent = error.message || "Нет соединения с сервером.";
    } finally {
      button.disabled = false;
    }
  });

  // Тема
  const theme = byId("theme");
  function setTheme(dark) {
    document.documentElement.classList.toggle("dark", dark);
    theme?.setAttribute("aria-pressed", String(dark));
    theme?.setAttribute("aria-label", dark ? "Включить светлую тему" : "Включить тёмную тему");
  }
  try {
    setTheme(localStorage.getItem("landscope-theme") === "dark");
  } catch {}
  theme?.addEventListener("click", () => {
    const dark = !document.documentElement.classList.contains("dark");
    setTheme(dark);
    try {
      localStorage.setItem("landscope-theme", dark ? "dark" : "light");
    } catch {}
  });

  renderIdentity();
  renderSubscription();
  renderQuotaSummary();
  await Promise.all([loadOrders(), loadOrg(), loadDevices(), loadExportsHistory()]);

  byId("profile-status").hidden = true;
  byId("profile-content").hidden = false;

  // Локальная навигация по секциям ЛК
  const sectionLinks = [...document.querySelectorAll('.profile-local-nav a[href^="#"]')];
  const sections = sectionLinks.map((link) => document.querySelector(link.getAttribute("href"))).filter(Boolean);
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let requestedSection = null;
  let navigationTimer;

  document.querySelectorAll('.profile-local-nav a[href^="#"],.profile-back').forEach((link) => {
    link.addEventListener("click", (event) => {
      const target = document.querySelector(link.getAttribute("href"));
      if (!target) return;
      event.preventDefault();
      requestedSection = target;
      clearTimeout(navigationTimer);
      const header = document.querySelector("body > .header,body > .site-header");
      const offset = (header?.getBoundingClientRect().height || 0) + 20;
      window.scrollTo({
        top: Math.max(0, window.scrollY + target.getBoundingClientRect().top - offset),
        behavior: motion.matches ? "instant" : "smooth",
      });
      sectionLinks.forEach((item) => {
        if (item.hash === "#" + target.id) item.setAttribute("aria-current", "location");
        else item.removeAttribute("aria-current");
      });
      navigationTimer = setTimeout(() => {
        requestedSection = null;
        updateSection();
      }, 1000);
      history.replaceState(null, "", link.getAttribute("href"));
      target.setAttribute("tabindex", "-1");
      target.focus({ preventScroll: true });
    });
  });

  const topButton = document.querySelector(".profile-to-top");
  topButton?.addEventListener("click", () =>
    window.scrollTo({ top: 0, behavior: motion.matches ? "instant" : "smooth" }),
  );
  let scheduled = false;
  function updateSection() {
    scheduled = false;
    let active = sections[0];
    const headerHeight = document.querySelector("body > .header,body > .site-header")?.getBoundingClientRect().height || 0;
    for (const section of sections)
      if (section.getBoundingClientRect().top <= headerHeight + 40) active = section;
    if (window.scrollY > 0 && window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 5)
      active = sections.at(-1);
    if (requestedSection) active = requestedSection;
    sectionLinks.forEach((link) => {
      if (active && link.hash === "#" + active.id) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
    if (topButton) topButton.hidden = window.scrollY < 400;
  }
  window.addEventListener("scroll", () => {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(updateSection);
    }
  }, { passive: true });
  updateSection();
  if (["#settings", "#subscription", "#team", "#security"].includes(location.hash)) {
    requestAnimationFrame(() => document.querySelector(location.hash)?.scrollIntoView({ block: "start" }));
  }
})().catch((error) => {
  document.getElementById("profile-status").textContent = error.message || "Ошибка загрузки.";
});