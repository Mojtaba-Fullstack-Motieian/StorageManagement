/* فرم سند انبار: جست‌وجوی کالا، نمایش موجودی، انتخاب قطعه و ورود سریال */
(function () {
  "use strict";

  var form = document.getElementById("document-form");
  if (!form) return;

  var metaNode = document.getElementById("item-meta");
  var ITEM_META = {};
  try {
    ITEM_META = JSON.parse(metaNode ? metaNode.textContent : "{}") || {};
  } catch (error) {
    ITEM_META = {};
  }

  var DOC_TYPE = form.dataset.docType;
  var UNITS_URL = form.dataset.unitsUrl || "";
  var container = document.getElementById("line-container");
  var template = document.getElementById("empty-line-template");
  var totalForms = form.querySelector('input[name$="-TOTAL_FORMS"]');
  var optionCache = new WeakMap();

  function unitsUrlFor(itemId) {
    return UNITS_URL.replace("/0/", "/" + itemId + "/");
  }

  function el(card, role) {
    return card.querySelector('[data-role="' + role + '"]');
  }

  function inputBySuffix(card, suffix) {
    return card.querySelector('[name$="-' + suffix + '"]');
  }

  function parseList(value) {
    try {
      var parsed = JSON.parse(value || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (error) {
      return [];
    }
  }

  function isOutgoing(card) {
    if (DOC_TYPE === "issue") return true;
    if (DOC_TYPE !== "adjustment") return false;
    var direction = inputBySuffix(card, "direction");
    return direction ? direction.value === "out" : false;
  }

  function itemMeta(card) {
    var select = inputBySuffix(card, "item");
    if (!select || !select.value) return null;
    return ITEM_META[String(select.value)] || null;
  }

  /* ------------------------------------------------------------------ */
  /* انتخاب قطعه برای کالای رهگیری‌شده                                    */
  /* ------------------------------------------------------------------ */
  function renderUnits(card, units, preselected) {
    var list = el(card, "unit-list");
    var chosen = {};
    (preselected || []).forEach(function (id) {
      chosen[String(id)] = true;
    });
    list.innerHTML = "";
    if (!units.length) {
      list.appendChild(
        Object.assign(document.createElement("span"), {
          className: "muted small",
          textContent: "قطعه‌ای برای این کالا موجود نیست؛ ابتدا با رسید ورود، قطعه ثبت کنید.",
        })
      );
    } else {
      units.forEach(function (unit) {
        var wrapper = document.createElement("label");
        wrapper.className = "unit-option";
        var box = document.createElement("input");
        box.type = "checkbox";
        box.className = "form-check";
        box.value = String(unit.id);
        box.checked = Boolean(chosen[String(unit.id)]);
        box.addEventListener("change", function () {
          syncUnitSelection(card);
        });
        var text = document.createElement("span");
        text.textContent = unit.internal_id;
        wrapper.appendChild(box);
        wrapper.appendChild(text);
        if (unit.serial_number) {
          var serial = document.createElement("span");
          serial.className = "unit-serial";
          serial.textContent = "سریال: " + unit.serial_number;
          wrapper.appendChild(serial);
        }
        list.appendChild(wrapper);
      });
    }
    syncUnitSelection(card);
  }

  function selectedUnitIds(card) {
    var boxes = el(card, "unit-list").querySelectorAll('input[type="checkbox"]');
    var ids = [];
    boxes.forEach(function (box) {
      if (box.checked) ids.push(parseInt(box.value, 10));
    });
    return ids;
  }

  function syncUnitSelection(card) {
    var ids = selectedUnitIds(card);
    var hidden = inputBySuffix(card, "units_json");
    if (hidden) hidden.value = JSON.stringify(ids);
    el(card, "unit-count").textContent = String(ids.length);
    setDerivedQuantity(card, ids.length);
  }

  function loadUnits(card) {
    var select = inputBySuffix(card, "item");
    var list = el(card, "unit-list");
    if (!select || !select.value) {
      list.innerHTML = '<span class="muted small">ابتدا کالا را انتخاب کنید.</span>';
      return;
    }
    var current = selectedUnitIds(card);
    var search = el(card, "unit-search");
    var url = unitsUrlFor(select.value);
    if (search && search.value.trim()) {
      url += "?q=" + encodeURIComponent(search.value.trim());
    }
    list.innerHTML = '<span class="muted small">در حال بارگذاری…</span>';
    fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(function (response) {
        return response.ok ? response.json() : Promise.reject(response.status);
      })
      .then(function (data) {
        renderUnits(card, data.units || [], current);
      })
      .catch(function () {
        list.innerHTML = '<span class="error-text">دریافت فهرست قطعه‌ها ناموفق بود؛ صفحه را بازخوانی کنید.</span>';
      });
  }

  /* ------------------------------------------------------------------ */
  /* ورود شماره سریال قطعه‌های جدید                                      */
  /* ------------------------------------------------------------------ */
  function addSerialRow(card, value) {
    var row = document.createElement("div");
    row.className = "serial-row";
    var input = document.createElement("input");
    input.type = "text";
    input.className = "form-input";
    input.placeholder = "شماره سریال کارخانه (اختیاری)";
    input.value = value || "";
    input.addEventListener("input", function () {
      syncSerials(card);
    });
    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn btn-sm btn-ghost";
    remove.textContent = "حذف";
    remove.addEventListener("click", function () {
      row.remove();
      syncSerials(card);
    });
    row.appendChild(input);
    row.appendChild(remove);
    el(card, "serial-list").appendChild(row);
    syncSerials(card);
    return input;
  }

  function syncSerials(card) {
    var rows = el(card, "serial-list").querySelectorAll("input");
    var values = [];
    rows.forEach(function (input) {
      values.push(input.value.trim());
    });
    var hidden = inputBySuffix(card, "serials_json");
    if (hidden) hidden.value = JSON.stringify(values);
    el(card, "serial-count").textContent = String(values.length);
    setDerivedQuantity(card, values.length);
  }

  function setDerivedQuantity(card, count) {
    var qty = inputBySuffix(card, "quantity");
    var meta = itemMeta(card);
    if (!qty || !meta || !meta.is_serial) return;
    qty.value = String(count);
    qty.readOnly = true;
  }

  /* ------------------------------------------------------------------ */
  /* به‌روزرسانی وضعیت یک قلم                                            */
  /* ------------------------------------------------------------------ */
  function refreshLine(card, options) {
    options = options || {};
    var meta = itemMeta(card);
    var qty = inputBySuffix(card, "quantity");
    var hint = el(card, "hint");
    var serialBlock = el(card, "serial-block");
    var unitBlock = el(card, "unit-block");

    serialBlock.hidden = true;
    unitBlock.hidden = true;
    if (qty) qty.readOnly = false;

    if (!meta) {
      hint.textContent = "";
      return;
    }

    hint.innerHTML =
      "موجودی فعلی: <strong>" + meta.stock + " " + meta.unit + "</strong>" +
      (meta.is_serial ? ' — <span class="badge badge-serial">رهگیری تک‌قطعه‌ای</span>' : "");

    if (!meta.is_serial) {
      return;
    }

    if (isOutgoing(card)) {
      unitBlock.hidden = false;
      if (!options.keepUnits) {
        var hiddenUnits = inputBySuffix(card, "units_json");
        if (hiddenUnits) hiddenUnits.value = "[]";
      }
      loadUnits(card);
    } else {
      serialBlock.hidden = false;
      if (!options.keepSerials) {
        var hiddenSerials = inputBySuffix(card, "serials_json");
        if (hiddenSerials) hiddenSerials.value = "[]";
        el(card, "serial-list").innerHTML = "";
        addSerialRow(card, "");
      } else {
        syncSerials(card);
      }
    }
  }

  /* ------------------------------------------------------------------ */
  /* پیوند رویدادهای یک قلم                                              */
  /* ------------------------------------------------------------------ */
  function filterOptions(select, query) {
    var cache = optionCache.get(select);
    if (!cache) {
      cache = Array.prototype.map.call(select.options, function (option) {
        return { value: option.value, text: option.textContent };
      });
      optionCache.set(select, cache);
    }
    var selectedValue = select.value;
    var needle = (query || "").trim().toLowerCase();
    select.innerHTML = "";
    cache.forEach(function (entry) {
      if (entry.value === "") {
        select.appendChild(new Option(entry.text, entry.value, false, selectedValue === ""));
        return;
      }
      if (needle && entry.text.toLowerCase().indexOf(needle) === -1) return;
      select.appendChild(new Option(entry.text, entry.value, false, selectedValue === entry.value));
    });
    if (selectedValue && !Array.prototype.some.call(select.options, function (option) {
      return option.value === selectedValue;
    })) {
      var original = cache.filter(function (entry) {
        return entry.value === selectedValue;
      })[0];
      if (original) {
        select.appendChild(new Option(original.text, original.value, false, true));
      }
    }
  }

  function bindLine(card) {
    var select = inputBySuffix(card, "item");
    var filter = el(card, "item-filter");
    var direction = inputBySuffix(card, "direction");
    var search = el(card, "unit-search");
    var removeButton = card.querySelector('[data-action="remove-line"]');

    if (select) {
      select.addEventListener("change", function () {
        refreshLine(card);
      });
      if (!optionCache.has(select)) {
        optionCache.set(
          select,
          Array.prototype.map.call(select.options, function (option) {
            return { value: option.value, text: option.textContent };
          })
        );
      }
      if (select.value) {
        refreshLine(card, {
          keepSerials: true,
          keepUnits: true,
        });
      }
    }

    if (filter) {
      filter.addEventListener("input", function () {
        filterOptions(select, filter.value);
      });
    }

    if (direction) {
      direction.addEventListener("change", function () {
        refreshLine(card);
      });
    }

    if (search) {
      var timer = null;
      search.addEventListener("input", function () {
        window.clearTimeout(timer);
        timer = window.setTimeout(function () {
          loadUnits(card);
        }, 250);
      });
    }

    card.querySelectorAll('[data-action="add-serial"]').forEach(function (button) {
      button.addEventListener("click", function () {
        var input = addSerialRow(card, "");
        input.focus();
      });
    });

    card.querySelectorAll('[data-action="add-serial-5"]').forEach(function (button) {
      button.addEventListener("click", function () {
        for (var index = 0; index < 5; index += 1) addSerialRow(card, "");
      });
    });

    card.querySelectorAll('[data-action="clear-serials"]').forEach(function (button) {
      button.addEventListener("click", function () {
        el(card, "serial-list").innerHTML = "";
        syncSerials(card);
      });
    });

    if (removeButton) {
      removeButton.addEventListener("click", function () {
        var deleteBox = el(card, "delete-holder")
          ? el(card, "delete-holder").querySelector("input")
          : null;
        var holder = card.querySelector('[name$="-id"]');
        if (deleteBox && holder && holder.value) {
          deleteBox.checked = true;
          card.style.display = "none";
          card.setAttribute("data-deleted", "yes");
        } else {
          card.remove();
        }
        renumber();
      });
    }
  }

  function renumber() {
    var visible = container.querySelectorAll('[data-line-index]:not([data-deleted="yes"])');
    var number = 0;
    visible.forEach(function (card) {
      number += 1;
      var label = el(card, "line-number");
      if (label) label.textContent = String(number);
    });
  }

  function addLine() {
    var index = parseInt(totalForms.value, 10) || 0;
    var html = template.innerHTML.replace(/__prefix__/g, String(index));
    container.insertAdjacentHTML("beforeend", html);
    totalForms.value = String(index + 1);
    var card = container.lastElementChild;
    bindLine(card);
    var filter = el(card, "item-filter");
    if (filter) filter.focus();
    renumber();
  }

  var addButton = document.getElementById("add-line-btn");
  if (addButton) addButton.addEventListener("click", addLine);

  Array.prototype.forEach.call(container.children, function (card) {
    if (card.matches && card.matches("[data-line-index]")) bindLine(card);
  });
  renumber();
})();
