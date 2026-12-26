/*
 * Shop Assistant chat button.
 *
 * A store adds one line to its site:
 *
 *   <script src="https://SHOP-ASSISTANT/widget.js" data-tenant="PUBLIC_ID"
 *           data-identity-endpoint="/api/support/identity-token" async></script>
 *
 * data-tenant             the store's public id
 * data-identity-endpoint  optional. A path on the store's own site that returns
 *                         { token, expiresAt } for the signed-in customer, or 401.
 *
 * The script adds a chat button to the corner of the page. Pressing it opens the
 * Shop Assistant chat page in an iframe. Nothing else on the page is touched.
 */
(function () {
  "use strict";

  if (window.__shopAssistantWidget) return;

  var script =
    document.currentScript ||
    document.querySelector('script[data-tenant][src*="widget.js"]');
  if (!script) return;

  var tenant = (script.getAttribute("data-tenant") || "").trim();
  if (!tenant) {
    if (window.console) console.warn("[Shop Assistant] The widget script needs a data-tenant attribute.");
    return;
  }

  var shopAssistantOrigin;
  try {
    shopAssistantOrigin = new URL(script.src, window.location.href).origin;
  } catch {
    return;
  }

  // The identity endpoint must be on the store's own site: the customer's
  // session cookie is sent with the request.
  var identityUrl = null;
  var endpointAttr = (script.getAttribute("data-identity-endpoint") || "").trim();
  if (endpointAttr) {
    try {
      var resolved = new URL(endpointAttr, window.location.origin);
      if (resolved.origin === window.location.origin) identityUrl = resolved.href;
    } catch {
      identityUrl = null;
    }
  }

  window.__shopAssistantWidget = true;

  var OPEN_KEY = "agentx:open:" + tenant;
  var ACCENT = "#4f46e5";
  var Z_INDEX = "2147483000";
  var ICON_CHAT =
    '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
    '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H11l-4.5 4v-4A2.5 2.5 0 0 1 4 13.5v-8z" ' +
    'stroke="#fff" stroke-width="1.8" stroke-linejoin="round"/></svg>';
  var ICON_CLOSE =
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
    '<path d="M6 6l12 12M18 6L6 18" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/></svg>';

  var button = null;
  var panel = null;
  var iframe = null;
  var frameReady = false;
  var isOpen = false;
  var smallScreen = window.matchMedia ? window.matchMedia("(max-width: 480px)") : null;

  function remembered() {
    try {
      return window.sessionStorage.getItem(OPEN_KEY) === "1";
    } catch {
      return false;
    }
  }

  function remember(open) {
    try {
      if (open) window.sessionStorage.setItem(OPEN_KEY, "1");
      else window.sessionStorage.removeItem(OPEN_KEY);
    } catch {
      /* storage is not available: the panel just starts closed on the next page */
    }
  }

  function setStyles(el, styles) {
    for (var name in styles) {
      if (Object.prototype.hasOwnProperty.call(styles, name)) el.style.setProperty(name, styles[name], "important");
    }
  }

  function layout() {
    var small = !!(smallScreen && smallScreen.matches);
    if (panel) {
      if (small) {
        setStyles(panel, {
          top: "0",
          left: "0",
          right: "0",
          bottom: "0",
          width: "100%",
          height: "100%",
          "max-height": "none",
          "border-radius": "0",
        });
      } else {
        setStyles(panel, {
          top: "auto",
          left: "auto",
          right: "20px",
          bottom: "92px",
          width: "380px",
          height: "560px",
          "max-height": "calc(100vh - 112px)",
          "border-radius": "16px",
        });
      }
      setStyles(panel, { display: isOpen ? "block" : "none" });
    }
    if (button) {
      // On a small phone the open panel covers the page; it has its own close button.
      setStyles(button, { display: isOpen && small ? "none" : "flex" });
      button.innerHTML = isOpen ? ICON_CLOSE : ICON_CHAT;
      button.setAttribute("aria-label", isOpen ? "Close chat" : "Open chat");
      button.setAttribute("aria-expanded", isOpen ? "true" : "false");
    }
  }

  function post(message) {
    if (iframe && frameReady && iframe.contentWindow) {
      iframe.contentWindow.postMessage(message, shopAssistantOrigin);
    }
  }

  function fetchIdentityToken() {
    if (!identityUrl || !window.fetch) return Promise.resolve(null);
    return window
      .fetch(identityUrl, {
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "application/json" },
      })
      .then(function (res) {
        return res.ok ? res.json() : null;
      })
      .then(function (body) {
        return body && typeof body.token === "string" && body.token ? body.token : null;
      })
      .catch(function () {
        return null;
      });
  }

  function sendIdentity() {
    fetchIdentityToken().then(function (token) {
      post({ type: "shopassistant:identity", token: token });
    });
  }

  function createPanel() {
    panel = document.createElement("div");
    panel.id = "shop-assistant-chat-panel";
    setStyles(panel, {
      position: "fixed",
      "z-index": Z_INDEX,
      margin: "0",
      padding: "0",
      border: "0",
      background: "#fff",
      overflow: "hidden",
      "box-shadow": "0 12px 40px rgba(0, 0, 0, 0.22)",
      display: "none",
    });

    iframe = document.createElement("iframe");
    iframe.title = "Support chat";
    iframe.src =
      shopAssistantOrigin +
      "/widget?store=" +
      encodeURIComponent(tenant) +
      "&origin=" +
      encodeURIComponent(window.location.origin);
    setStyles(iframe, {
      display: "block",
      width: "100%",
      height: "100%",
      border: "0",
      margin: "0",
      padding: "0",
      background: "#fff",
    });

    panel.appendChild(iframe);
    document.body.appendChild(panel);
  }

  function open() {
    if (isOpen) return;
    isOpen = true;
    remember(true);
    if (!panel) {
      createPanel();
    } else {
      // The customer may have signed in or out since the panel was last open.
      post({ type: "shopassistant:visibility", open: true });
      if (frameReady) sendIdentity();
    }
    layout();
  }

  function close() {
    if (!isOpen) return;
    isOpen = false;
    remember(false);
    post({ type: "shopassistant:visibility", open: false });
    layout();
    if (button) button.focus();
  }

  function onMessage(event) {
    // Only our own chat page, in our own iframe, is listened to.
    if (event.origin !== shopAssistantOrigin) return;
    if (!iframe || event.source !== iframe.contentWindow) return;
    var data = event.data;
    if (!data || typeof data !== "object") return;

    if (data.type === "shopassistant:ready") {
      frameReady = true;
      sendIdentity();
      post({ type: "shopassistant:visibility", open: isOpen });
    } else if (data.type === "shopassistant:close") {
      close();
    }
  }

  function start() {
    if (button) return;

    button = document.createElement("button");
    button.type = "button";
    button.id = "shop-assistant-chat-button";
    setStyles(button, {
      position: "fixed",
      right: "20px",
      bottom: "20px",
      width: "56px",
      height: "56px",
      margin: "0",
      padding: "0",
      border: "0",
      "border-radius": "50%",
      background: ACCENT,
      color: "#fff",
      cursor: "pointer",
      "align-items": "center",
      "justify-content": "center",
      "box-shadow": "0 6px 20px rgba(0, 0, 0, 0.25)",
      "z-index": Z_INDEX,
      display: "flex",
    });
    button.addEventListener("click", function () {
      if (isOpen) close();
      else open();
    });
    document.body.appendChild(button);

    window.addEventListener("message", onMessage);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && isOpen) close();
    });
    if (smallScreen) {
      if (smallScreen.addEventListener) smallScreen.addEventListener("change", layout);
      else if (smallScreen.addListener) smallScreen.addListener(layout);
    }

    layout();
    if (remembered()) open();
  }

  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start);
})();
