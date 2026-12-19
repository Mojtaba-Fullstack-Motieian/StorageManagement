document.querySelectorAll("[data-review-form]").forEach(form => {
  const section = form.querySelector("[data-decision-section]");
  const select = section.querySelector('select[name="item"]');
  const quantity = section.querySelector('[name="quantity"]');
  const preview = section.querySelector("[data-supply-preview]");
  const stockField = section.querySelector('[name="preview_stock"]');
  const read = id => JSON.parse(document.getElementById(id).textContent);
  const stocks = read("item-stock-info");
  const format = new Intl.NumberFormat("fa-IR", {maximumFractionDigits: 3});
  const display = value => format.format(value);

  function refresh() {
    const info = stocks[select.value];
    const total = Number(quantity.value || form.dataset.requestedQty);
    stockField.value = "";
    preview.hidden = !info || !(total > 0);
    if (preview.hidden) return;
    const stock = Math.min(total, Number(info.free));
    const buy = Number((total - stock).toFixed(3));
    stockField.value = stock.toFixed(3);
    preview.querySelector("[data-supply-total]").textContent = display(total);
    preview.querySelector("[data-supply-stock]").textContent = display(stock);
    preview.querySelector("[data-supply-buy]").textContent = display(buy);
    preview.querySelectorAll("[data-supply-unit]").forEach(node => { node.textContent = info.unit; });
    preview.querySelector(".supply-bar span").style.width = (stock / total * 100) + "%";
    preview.querySelector("[data-supply-split]").hidden = !stock || !buy;
    preview.querySelector("[data-supply-info]").textContent =
      "موجودی آزاد: " + display(info.free) + " " + info.unit +
      (Number(info.reserved) ? " · رزرو سایر درخواست‌ها: " + display(info.reserved) : "") +
      " · پیشنهاد ابتدا برای تأیید متقاضی ارسال می‌شود.";
  }

  function showSelection() {
    section.hidden = !form.querySelector('input[name="decision"]:checked');
    section.querySelectorAll("input, select, textarea, button").forEach(field => {
      field.disabled = section.hidden;
    });
    refresh();
  }

  setupItemCategoryFilter(form.querySelector("[data-category-filter]"), select,
    read("review-categories"), read("item-categories"));
  form.querySelector('[name="decision"]').addEventListener("change", showSelection);
  select.addEventListener("change", refresh);
  quantity.addEventListener("input", refresh);
  window.addEventListener("pageshow", showSelection);
  showSelection();
});
