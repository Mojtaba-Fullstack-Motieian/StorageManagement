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
  updateSections();
});
