function setupItemSearch(select) {
  const input = document.createElement("input");
  input.type = "text";
  input.className = "form-input";
  input.autocomplete = "off";
  input.placeholder = "بخشی از نام یا کد کالا را بنویسید…";
  input.setAttribute("aria-label", "جست‌وجوی کالا");
  const results = select.parentElement.querySelector('[data-role="item-results"]') || document.createElement("div");
  results.className = "item-search-results";
  results.hidden = true;
  select.before(input, results);

  function normalize(text) {
    return text.toLowerCase().replace(/[يى]/g, "ی").replace(/ك/g, "ک")
      .replace(/[\s\u200c\u064b-\u065f]/g, "");
  }

  function render() {
    const query = normalize(input.value);
    results.textContent = "";
    results.hidden = !query;
    if (!query) return;
    for (const option of select.options) {
      if (!option.value || option.disabled || !normalize(option.text).includes(query)) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = option.text;
      button.onclick = () => {
        select.value = option.value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      };
      results.appendChild(button);
    }
    if (!results.childElementCount) results.textContent = "کالایی پیدا نشد.";
  }

  input.addEventListener("input", render);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter") event.preventDefault();
    if (event.key === "Escape") results.hidden = true;
  });
  select.addEventListener("change", () => {
    input.value = "";
    results.hidden = true;
  });
  new MutationObserver(render).observe(select, { childList: true });
  return input;
}

document.querySelectorAll('select[name="item"], select[name$="-item"]').forEach(setupItemSearch);
