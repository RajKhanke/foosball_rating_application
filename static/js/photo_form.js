// Attaches the live-photo widget to every <form data-photo-form>.
// The form needs an element with [data-capture] and a hidden input named photo_data.
(function () {
  document.querySelectorAll("form[data-photo-form]").forEach(function (form) {
    var holder = form.querySelector("[data-capture]");
    var input = form.querySelector("input[name='photo_data']");
    if (!holder || !input) { return; }
    FaceCapture(holder, { input: input });
    form.addEventListener("submit", function (e) {
      if (form.dataset.photoRequired === "1" && !input.value) {
        e.preventDefault();
        alert("Please take a live photo first.");
      }
    });
  });
})();
