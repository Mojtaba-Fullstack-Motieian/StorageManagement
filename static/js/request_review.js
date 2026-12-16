function setupCategoryFilter(container, select) {
  const categories = JSON.parse(document.getElementById("review-categories").textContent);
  const itemCategories = JSON.parse(document.getElementById("item-categories").textContent);
  const options = Array.from(select.options);
  function filterItems(root) {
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
    if (previous !== select.value) select.dispatchEvent(new Event("change"));
  }

  const children = mountCategoryPicker(container, categories, {onChange: filterItems});
}

document.querySelectorAll("[data-review-form]").forEach((form) => {
  const updateSections = () => {
    const choice = form.querySelector('input[name="decision"]:checked')?.value;
    form.querySelectorAll("[data-decision-section]").forEach((section) => {
      const visible = section.dataset.decisionSection.split(" ").includes(choice);
      section.hidden = !visible;
      section.querySelectorAll("input, select, textarea").forEach((input) => {
        input.disabled = !visible;
      });
    });
  };
  form.querySelectorAll('input[name="decision"]').forEach((input) => {
    input.addEventListener("change", updateSections);
  });

  const itemSelect = form.querySelector('select[name="item"]');
  const matchLabel = form.querySelector("[data-match-label]");
  const classesEl = document.getElementById("item-classes");
  if (itemSelect && matchLabel && classesEl) {
    const classes = JSON.parse(classesEl.textContent);
    const syncLabel = () => {
      const itemClass = classes[itemSelect.value];
      matchLabel.textContent = itemClass === "general" ? "بررسی و ارسال برای مدیر" : "بررسی و ارسال برای متقاضی";
    };
    itemSelect.addEventListener("change", syncLabel);
    setupCategoryFilter(form.querySelector("[data-category-filter]"), itemSelect);
    syncLabel();
  }
  updateSections();
});
