jalaliDatepicker.startWatch({ selector: ".editor-form .jalali-date", autoShow: false, autoReadOnlyInput: false });

document.querySelectorAll(".editor-form .jalali-date").forEach((input) => {
  const wrapper = document.createElement("div");
  wrapper.className = "request-date-control";
  input.before(wrapper);
  wrapper.append(input);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "request-date-button";
  const label = document.querySelector(`label[for="${input.id}"]`);
  button.setAttribute("aria-label", `انتخاب ${label ? label.textContent.trim() : "تاریخ"}`);
  button.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18M7 14h.01M12 14h.01M17 14h.01M7 18h.01M12 18h.01"/></svg>';
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    jalaliDatepicker.show(input);
  });
  wrapper.append(button);
});
