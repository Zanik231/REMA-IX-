"use strict";

for (const navigation of document.querySelectorAll(".section-nav")) {
  const menus = Array.from(navigation.querySelectorAll(".section-tab > details"));
  for (const tab of navigation.querySelectorAll(".section-tab")) {
    const destination = tab.querySelector(".section-action")?.getAttribute("href");
    const action = tab.querySelector(".section-action");
    if (action) {
      action.removeAttribute("href");
      action.setAttribute("role", "button");
      action.setAttribute("tabindex", "0");
      action.setAttribute("aria-haspopup", "true");
      action.addEventListener("click", (event) => {
        event.preventDefault();
        const menu = tab.querySelector("details");
        if (menu) menu.open = !menu.open;
      });
      action.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        const menu = tab.querySelector("details");
        if (menu) menu.open = !menu.open;
      });
    }
    const commercial = tab.querySelector('.section-links [data-section="commercial"]');
    if (commercial) commercial.setAttribute("href", "/index.html");
    for (const link of tab.querySelectorAll('.section-links [data-section="residential"], .section-links [data-section="land"]')) {
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
      link.setAttribute("tabindex", "-1");
    }
  }

  function closeOtherMenus(current) {
    for (const menu of menus) {
      if (menu !== current) menu.open = false;
    }
  }

  for (const menu of menus) {
    const tab = menu.closest(".section-tab");
    const arrow = menu.querySelector("summary");

    tab.addEventListener("pointerenter", (event) => {
      if (event.pointerType !== "mouse") return;
      closeOtherMenus(menu);
      menu.open = true;
    });

    tab.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "mouse" && !menu.contains(document.activeElement)) {
        menu.open = false;
      }
    });

    menu.addEventListener("toggle", () => {
      if (menu.open) closeOtherMenus(menu);
    });

    tab.addEventListener("focusout", (event) => {
      if (!tab.contains(event.relatedTarget) && !tab.matches(":hover")) {
        menu.open = false;
      }
    });

    tab.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !menu.open) return;
      event.preventDefault();
      menu.open = false;
      arrow.focus();
    });
  }

  document.addEventListener("click", (event) => {
    closeOtherMenus(event.target.closest(".section-tab > details"));
  });
}
