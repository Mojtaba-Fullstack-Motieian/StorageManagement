function mountCategoryPicker(container, categories, {value = "", onChange, includeUnknown = false, rootLabel = "دسته‌بندی کالا", rootPlaceholder = "همهٔ دسته‌ها"}) {
  const rows = new Map(categories.map(row => [String(row.id), row]));
  const children = new Map();
  for (const [id, row] of rows) {
    const parent = String(row.parent_id);
    const key = rows.has(parent) ? parent : "";
    if (!children.has(key)) children.set(key, []);
    children.get(key).push({id, name: row.name});
  }
  if (includeUnknown) {
    if (!children.has("")) children.set("", []);
    children.get("").push({id: "unknown", name: "بدون دسته‌بندی"});
  }

  const path = [];
  const visited = new Set();
  let current = value;
  while (current && !visited.has(current)) {
    path.unshift(current);
    visited.add(current);
    const parent = String(rows.get(current)?.parent_id);
    current = rows.has(parent) ? parent : "";
  }

  function addLevel(parent, depth) {
    const choices = children.get(parent);
    if (!choices?.length) return;
    const field = document.createElement("div");
    field.className = "field";
    const label = document.createElement("label");
    const input = document.createElement("input");
    const control = document.createElement("div");
    control.className = "category-control";
    const list = document.createElement("div");
    list.className = "category-options";
    list.hidden = true;
    input.type = "search";
    input.id = container.id + "-" + depth;
    label.htmlFor = input.id;
    label.textContent = parent ? "زیردستهٔ " + rows.get(parent).name : rootLabel;
    input.placeholder = parent ? "همهٔ زیردسته‌ها" : rootPlaceholder;
    input.autocomplete = "off";
    list.id = input.id + "-choices";
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("aria-expanded", "false");
    const initial = choices.find(choice => choice.id === path[depth]);
    input.value = initial?.name ?? "";
    let selected = initial?.id ?? "";
    function select(next) {
      if (next === selected) return;
      selected = next;
      path.length = depth;
      while (field.nextElementSibling) field.nextElementSibling.remove();
      onChange(next || parent);
      if (next) addLevel(next, depth + 1);
    }

    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
    }

    function show(query = "") {
      const normalize = text => text.trim().toLocaleLowerCase().replaceAll("ي", "ی").replaceAll("ك", "ک");
      const matches = choices.filter(choice => normalize(choice.name).includes(normalize(query)));
      list.replaceChildren();
      for (const choice of matches) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = choice.name;
        button.addEventListener("click", () => {
          input.value = choice.name;
          select(choice.id);
          input.focus();
          close();
        });
        list.append(button);
      }
      list.hidden = !matches.length;
      input.setAttribute("aria-expanded", String(!list.hidden));
    }

    input.addEventListener("click", () => show(selected ? "" : input.value));
    input.addEventListener("input", () => {
      select(choices.find(choice => choice.name === input.value)?.id ?? "");
      show(input.value);
    });
    control.addEventListener("focusout", event => {
      if (!control.contains(event.relatedTarget)) close();
    });
    control.addEventListener("keydown", event => {
      if (event.key === "Escape" && !list.hidden) {
        event.preventDefault();
        input.focus();
        close();
      }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      event.preventDefault();
      if (list.hidden) show(selected ? "" : input.value);
      const target = event.target === input
        ? (event.key === "ArrowDown" ? list.firstElementChild : list.lastElementChild)
        : (event.key === "ArrowDown" ? event.target.nextElementSibling : event.target.previousElementSibling);
      (target || input).focus();
    });
    control.append(input, list);
    field.append(label, control);
    container.append(field);
  }

  addLevel("", 0);
  for (let depth = 0; depth < path.length; depth++) addLevel(path[depth], depth + 1);
  return children;
}

function setupItemCategoryFilter(container, select, categories, itemCategories) {
  const options = Array.from(select.options);
  const children = mountCategoryPicker(container, categories, {
    onChange(root) {
      const branch = new Set([root]);
      for (const id of branch) {
        for (const child of children.get(id) || []) branch.add(child.id);
      }
      const previous = select.value;
      select.replaceChildren(...options.filter(option =>
        !root || !option.value || branch.has(String(itemCategories[option.value]))
      ));
      select.value = previous;
      if (select.selectedIndex < 0) select.value = "";
      if (previous !== select.value) select.dispatchEvent(new Event("change", { bubbles: true }));
    },
  });
}

document.querySelectorAll("[data-search-category]").forEach(wrapper => {
  const fallback = wrapper.querySelector("[data-category-fallback]");
  const select = fallback.querySelector("select");
  mountCategoryPicker(wrapper.querySelector("[data-category-levels]"),
    JSON.parse(document.getElementById("search-categories").textContent), {
      value: select.value,
      onChange: value => { select.value = value; },
      includeUnknown: true,
    });
  fallback.hidden = true;
  wrapper.querySelectorAll("[data-category-error]").forEach(error => { error.hidden = false; });
});

document.querySelectorAll("[data-form-category]").forEach(wrapper => {
  const fallback = wrapper.querySelector("[data-category-fallback]");
  const select = fallback.querySelector("select");
  const allowed = new Set(Array.from(select.options, option => option.value));
  mountCategoryPicker(wrapper.querySelector("[data-category-levels]"),
    JSON.parse(document.getElementById("category-tree").textContent), {
      value: select.value,
      rootLabel: select.labels[0].textContent,
      rootPlaceholder: select.name === "parent" ? "بدون والد (دستهٔ اصلی)" : "انتخاب دسته",
      onChange: value => { select.value = allowed.has(value) ? value : ""; },
    });
  fallback.hidden = true;
  wrapper.querySelectorAll("[data-category-error]").forEach(error => { error.hidden = false; });
});
