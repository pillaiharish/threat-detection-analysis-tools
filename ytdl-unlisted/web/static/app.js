// Minimal client-side JS. HTMX handles polling and partial swaps.
// This file only adds a tiny enhancement: disable the scan form while
// a scan is running so a second submission cannot race.

document.body.addEventListener("htmx:afterRequest", function (e) {
  const form = document.querySelector(".scan-form");
  if (form && e.detail.verb === "post" && e.detail.pathInfo.requestPath === "/scan") {
    form.querySelector("button").textContent = "Submitted…";
    form.querySelector('input[name="channel"]').setAttribute("readonly", "");
  }
});