// Retire keys from earlier builds without touching unrelated browser data.
for (const store of ["localStorage", "sessionStorage"]) {
  try {
    for (const key of ["token", "authToken", "access_token", "refresh_token", "library_token"]) {
      window[store].removeItem(key);
    }
  } catch {
    // Private browsing may disable storage.
  }
}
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
