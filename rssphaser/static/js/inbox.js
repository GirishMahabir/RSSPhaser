// Keyboard shortcuts for the inbox: j and k move between articles, o opens the preview,
// r marks the article read and d dismisses it.
(function () {
  "use strict";

  var TYPING_FIELDS = "textarea, select, input:not([type=checkbox]):not([type=radio])";
  var lastItemId = null;

  function currentItem() {
    var focused = document.activeElement;
    return focused ? focused.closest(".items .item") : null;
  }

  function firstControl(item) {
    return item.querySelector("a, button");
  }

  function focusItem(item) {
    var control = item && firstControl(item);
    if (control) {
      control.focus();
    }
  }

  function moveFrom(item, direction) {
    var items = Array.prototype.slice.call(document.querySelectorAll(".items .item"));
    var index = item ? items.indexOf(item) + direction : 0;
    focusItem(items[Math.max(0, Math.min(index, items.length - 1))]);
  }

  function pressButton(item, selector) {
    var button = item && item.querySelector(selector);
    if (button) {
      button.click();
    }
  }

  function isTyping(event) {
    return event.target.matches(TYPING_FIELDS) || event.ctrlKey || event.metaKey || event.altKey;
  }

  document.addEventListener("keydown", function (event) {
    if (isTyping(event)) {
      return;
    }
    var item = currentItem();
    if (item) {
      lastItemId = item.id;
    }
    if (event.key === "j") {
      moveFrom(item, 1);
    } else if (event.key === "k") {
      moveFrom(item, -1);
    } else if (event.key === "o") {
      pressButton(item, ".item-title a");
    } else if (event.key === "r") {
      pressButton(item, "button[data-action=read]");
    } else if (event.key === "d") {
      pressButton(item, "button[data-action=dismiss]");
    }
  });

  // htmx replaces a row after read, dismiss and undo; keep the keyboard on that row.
  document.addEventListener("htmx:afterSettle", function () {
    var item = lastItemId && document.getElementById(lastItemId);
    if (item && !document.activeElement.closest(".items .item")) {
      focusItem(item);
    }
  });
})();
