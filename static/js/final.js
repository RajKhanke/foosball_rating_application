(function () {
  var CFG = JSON.parse(document.getElementById("final-config").textContent);

  // ---- Setup: pick 4 finalists, first live photo for anyone without a registered face ----
  var form = document.getElementById("final-setup-form");
  if (form) {
    var selects = Array.prototype.slice.call(form.querySelectorAll(".seed-select"));
    var consent = document.getElementById("final-consent");
    var captures = {};

    function needsPhoto(select) {
      var opt = select.options[select.selectedIndex];
      return !!(select.value && opt && opt.dataset.face === "0");
    }

    function refresh() {
      var chosen = selects.map(function (s) { return s.value; }).filter(Boolean);
      var anyPhoto = false;
      selects.forEach(function (select) {
        Array.prototype.forEach.call(select.options, function (opt) {
          if (opt.value) { opt.disabled = chosen.indexOf(opt.value) !== -1 && opt.value !== select.value; }
        });

        var box = select.closest(".seed-box");
        var photoBox = box.querySelector(".seed-photo");
        var input = photoBox.querySelector("input[type='hidden']");
        var show = needsPhoto(select);
        if (show) {
          anyPhoto = true;
          photoBox.querySelector(".seed-photo-name").textContent = select.options[select.selectedIndex].text.replace(/\s*\(.*\)$/, "");
          if (!captures[box.dataset.seed]) {
            captures[box.dataset.seed] = FaceCapture(photoBox.querySelector(".seed-capture"), { input: input });
          }
        } else if (captures[box.dataset.seed]) {
          captures[box.dataset.seed].reset();
        }
        if (!show) { input.value = ""; }
        photoBox.hidden = !show;
      });
      consent.hidden = !anyPhoto;
      consent.querySelector("input").required = anyPhoto && CFG.require_face;
    }

    selects.forEach(function (s) {
      s.addEventListener("change", function () {
        var key = s.closest(".seed-box").dataset.seed;
        if (captures[key]) { captures[key].reset(); }
        refresh();
      });
    });

    var autofillBtn = document.getElementById("autofill-top4-btn");
    if (autofillBtn) {
      autofillBtn.addEventListener("click", function () {
        CFG.top4.forEach(function (canonical, idx) {
          if (selects[idx]) { selects[idx].value = canonical; }
        });
        Object.keys(captures).forEach(function (k) { captures[k].reset(); });
        refresh();
      });
    }

    form.addEventListener("submit", function (e) {
      if (!CFG.require_face) { return; }
      var missing = selects.filter(function (s) {
        return needsPhoto(s) && !s.closest(".seed-box").querySelector(".seed-photo input[type='hidden']").value;
      });
      if (missing.length) {
        e.preventDefault();
        alert("Please take a live photo for: " + missing.map(function (s) {
          return s.options[s.selectedIndex].text.replace(/\s*\(.*\)$/, "");
        }).join(", "));
      }
    });

    refresh();
  }

  // ---- Completed match: unlock the score inputs for an edit ----
  document.querySelectorAll(".edit-match-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var matchForm = document.getElementById(btn.dataset.form);
      matchForm.querySelectorAll("input[type='number']").forEach(function (inp) {
        inp.removeAttribute("readonly");
        inp.style.borderColor = "#38bdf8";
      });
      btn.style.display = "none";
      var saveBtn = matchForm.querySelector(".save-match-btn");
      if (saveBtn) { saveBtn.style.display = "inline-block"; }
    });
  });
})();
