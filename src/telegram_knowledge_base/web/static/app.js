// Server-rendered forms remain fully functional without JavaScript.
// After a form posts and the server redirects back to the same page, keep the
// submitted item at the same place on screen and return focus to it instead of
// jumping to the top of the page and the site header.
(function () {
  "use strict";

  var STORAGE_KEY = "tkb-form-position";
  var MAX_AGE_MS = 30000;
  var ITEM_SELECTOR = "article, li, tr";

  function formAction(form) {
    return form.getAttribute("action") || window.location.pathname;
  }

  function formsWithAction(action) {
    return Array.prototype.filter.call(document.forms, function (form) {
      return formAction(form) === action;
    });
  }

  function anchorFor(form) {
    return form.closest(ITEM_SELECTOR) || form;
  }

  function remember(event) {
    var form = event.target;
    if (event.defaultPrevented || !(form instanceof HTMLFormElement)) {
      return;
    }
    if (form.hasAttribute("data-no-keep-position")) {
      return;
    }
    var action = formAction(form);
    var item = form.closest(ITEM_SELECTOR);
    var itemActions = [];
    if (item) {
      Array.prototype.forEach.call(item.querySelectorAll("form"), function (other) {
        if (other !== form) {
          itemActions.push(formAction(other));
        }
      });
    }
    var focused = form.contains(document.activeElement) ? document.activeElement : event.submitter;
    var focusIndex = Array.prototype.indexOf.call(form.elements, focused);
    var state = {
      path: form.getAttribute("data-keep-path") || window.location.pathname,
      at: Date.now(),
      action: action,
      index: formsWithAction(action).indexOf(form),
      itemActions: itemActions,
      top: anchorFor(form).getBoundingClientRect().top,
      scrollY: window.scrollY,
      focusIndex: focusIndex
    };
    try {
      window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (error) {
      // Storage may be unavailable; the page then behaves as before.
    }
  }

  function readState() {
    var raw = null;
    try {
      raw = window.sessionStorage.getItem(STORAGE_KEY);
      window.sessionStorage.removeItem(STORAGE_KEY);
    } catch (error) {
      return null;
    }
    if (!raw) {
      return null;
    }
    try {
      var state = JSON.parse(raw);
      if (state.path !== window.location.pathname) {
        return null;
      }
      if (Date.now() - state.at > MAX_AGE_MS) {
        return null;
      }
      return state;
    } catch (error) {
      return null;
    }
  }

  function findForm(state) {
    var matches = formsWithAction(state.action);
    if (matches.length) {
      return { form: matches[Math.min(Math.max(state.index, 0), matches.length - 1)], exact: true };
    }
    for (var i = 0; i < state.itemActions.length; i += 1) {
      var sibling = formsWithAction(state.itemActions[i])[0];
      if (sibling) {
        return { form: sibling, exact: false };
      }
    }
    return null;
  }

  function focusTarget(found, state) {
    var form = found.form;
    if (anchorFor(form).hidden) {
      return document.getElementById("source-list-status");
    }
    var element = found.exact ? form.elements[state.focusIndex] : null;
    if (!element || element.disabled || element.type === "hidden") {
      element = form.querySelector("button:not([disabled]), input:not([type=hidden]):not([disabled])");
    }
    var closed = element && element.closest(".feed-publications details:not([open]), .feed-controls details:not([open])");
    return closed ? closed.querySelector(":scope > summary") : element;
  }

  function restore() {
    var state = readState();
    if (!state) {
      return;
    }
    var found = findForm(state);
    var targetScroll = state.scrollY;
    if (found) {
      var anchor = anchorFor(found.form);
      if (anchor.hidden) {
        anchor = document.getElementById("source-list-status") || anchor;
      }
      targetScroll = window.scrollY + anchor.getBoundingClientRect().top - state.top;
    }
    var apply = function () {
      window.scrollTo(0, Math.max(targetScroll, 0));
    };
    apply();
    if (found) {
      var element = focusTarget(found, state);
      if (element) {
        try {
          element.focus({ preventScroll: true });
        } catch (error) {
          element.focus();
          apply();
        }
      }
    }
    // A URL fragment makes the browser scroll again once the page has loaded.
    if (document.readyState !== "complete") {
      window.addEventListener("load", apply, { once: true });
    }
  }

  document.addEventListener("submit", remember);
  restore();
})();
