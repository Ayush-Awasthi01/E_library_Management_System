const filters = document.querySelector("#filters");
if (filters) {
  filters
    .querySelectorAll("select, input[type=checkbox]")
    .forEach((control) => {
      control.addEventListener("change", () => filters.requestSubmit());
    });
}
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
