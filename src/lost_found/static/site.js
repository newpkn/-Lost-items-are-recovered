const section = document.querySelector("main").dataset.section;
for (const link of document.querySelectorAll("[data-page]")) {
  if (link.dataset.page === section) {
    link.classList.add("active");
    link.setAttribute("aria-current", "page");
  }
}
const menu = document.querySelector(".menu");
const nav = document.querySelector("#navigation");
function toggleNav(open) {
  nav.classList.toggle("open", open);
  menu.setAttribute("aria-expanded", String(open));
}
menu.addEventListener("click", () => toggleNav(!nav.classList.contains("open")));
document.addEventListener("keydown", event => {
  if (event.key === "Escape") toggleNav(false);
});
document.addEventListener("click", event => {
  if (!event.target.closest(".top")) toggleNav(false);
});
document.querySelector("[data-filters]")?.addEventListener("click", event => {
  const box = document.querySelector("#filterbox");
  box.hidden = !box.hidden;
  event.currentTarget.setAttribute("aria-expanded", String(!box.hidden));
});
for (const button of document.querySelectorAll("[data-kind]")) {
  button.addEventListener("click", () => {
    button.form.elements.kind.value = button.dataset.kind;
    button.form.requestSubmit();
  });
}
for (const button of document.querySelectorAll("[data-show]")) {
  button.addEventListener("click", () => {
    const field = button.previousElementSibling;
    const show = field.type === "password";
    field.type = show ? "text" : "password";
    button.querySelector("use").setAttribute("href", "/static/icons.svg#" + (show ? "EyeOff" : "Eye"));
    button.setAttribute("aria-label", show ? "ซ่อนรหัสผ่าน" : "แสดงรหัสผ่าน");
  });
}
document.addEventListener("submit", event => {
  const message = event.submitter?.dataset.confirm || event.target.dataset.confirm;
  if (message && !window.confirm(message)) {
    event.preventDefault();
    return;
  }
  // Disable after the browser has collected the data, so the clicked button's value is sent.
  setTimeout(() => {
    if (event.defaultPrevented) return;
    for (const control of event.target.elements) {
      if (control.type === "submit" && !control.disabled) {
        control.disabled = true;
        control.dataset.sent = "";
      }
    }
  }, 0);
});
// Coming back with the Back button can restore the page with its buttons still disabled.
window.addEventListener("pageshow", () => {
  for (const control of document.querySelectorAll("[data-sent]")) {
    control.disabled = false;
    delete control.dataset.sent;
  }
});
for (const file of document.querySelectorAll(".upload")) {
  let preview;
  file.addEventListener("change", () => {
    if (preview) { URL.revokeObjectURL(preview.src); preview.remove(); }
    if (!file.files[0]) return;
    preview = document.createElement("img");
    preview.className = "preview";
    preview.alt = "ตัวอย่างรูปที่เลือก";
    preview.src = URL.createObjectURL(file.files[0]);
    file.after(preview);
  });
}