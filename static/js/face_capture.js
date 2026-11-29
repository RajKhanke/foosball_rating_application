(function () {
  function FaceCapture(root, opts) {
    opts = opts || {};
    var canStream = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.isSecureContext);
    var useFile = !canStream;   // plain-HTTP pages can't open a live preview, so use the phone camera app
    var stream = null, dataUrl = "";

    root.classList.add("fc");
    root.innerHTML =
      '<div class="fc-stage">' +
        '<video class="fc-video" autoplay playsinline muted></video>' +
        '<img class="fc-shot" alt="Captured photo">' +
        '<div class="fc-placeholder">\uD83D\uDCF7</div>' +
      '</div>' +
      '<div class="fc-actions"></div>' +
      '<div class="fc-hint"></div>';

    var video = root.querySelector(".fc-video");
    var shot = root.querySelector(".fc-shot");
    var ph = root.querySelector(".fc-placeholder");
    var actions = root.querySelector(".fc-actions");
    var hint = root.querySelector(".fc-hint");

    var file = document.createElement("input");
    file.type = "file";
    file.accept = "image/*";
    file.setAttribute("capture", "user");   // opens the front camera on phones
    file.style.display = "none";
    root.appendChild(file);

    function mkBtn(label, cls) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "fc-btn " + (cls || "");
      b.textContent = label;
      actions.appendChild(b);
      return b;
    }
    var bOpen = mkBtn("\uD83D\uDCF7 Open camera", "fc-primary");
    var bSnap = mkBtn("\uD83D\uDCF8 Take photo", "fc-primary");
    var bFile = mkBtn("\uD83D\uDCF7 Take photo", "fc-primary");
    var bRetake = mkBtn("\u21BA Retake");

    function setHint(t) { hint.textContent = t || ""; }

    function render(state) {   // idle | live | done
      video.style.display = state === "live" ? "block" : "none";
      shot.style.display = state === "done" ? "block" : "none";
      ph.style.display = state === "idle" ? "block" : "none";
      bOpen.style.display = (state === "idle" && !useFile) ? "" : "none";
      bFile.style.display = (state === "idle" && useFile) ? "" : "none";
      bSnap.style.display = state === "live" ? "" : "none";
      bRetake.style.display = state === "done" ? "" : "none";
    }

    function stop() {
      if (stream) { stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; }
      video.srcObject = null;
    }

    function setData(url) {
      dataUrl = url || "";
      if (url) { shot.src = url; } else { shot.removeAttribute("src"); }
      if (opts.input) { opts.input.value = dataUrl; }
      if (opts.onChange) { opts.onChange(dataUrl); }
    }

    function open() {
      navigator.mediaDevices.getUserMedia({
        video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 960 } },
        audio: false
      }).then(function (s) {
        stream = s;
        video.srcObject = s;
        var p = video.play();
        if (p && p.catch) { p.catch(function () {}); }
        render("live");
        setHint("Centre the face in the frame, in good light. No cap, mask or sunglasses.");
      }).catch(function (e) {
        useFile = true;
        render("idle");
        setHint("Live preview unavailable (" + (e && e.name ? e.name : "blocked") + "). Using the phone camera app instead.");
      });
    }

    function drawScaled(source, w, h) {
      var s = Math.min(1, 800 / Math.max(w, h));
      var c = document.createElement("canvas");
      c.width = Math.round(w * s);
      c.height = Math.round(h * s);
      c.getContext("2d").drawImage(source, 0, 0, c.width, c.height);
      return c.toDataURL("image/jpeg", 0.9);
    }

    function snap() {
      if (!video.videoWidth) { setHint("Camera is still starting, try again."); return; }
      var url = drawScaled(video, video.videoWidth, video.videoHeight);
      stop();
      setData(url);
      render("done");
      setHint("");
    }

    function fromFile(f) {
      if (!f) { return; }
      var objUrl = URL.createObjectURL(f);
      var img = new Image();
      img.onload = function () {
        var url = drawScaled(img, img.width, img.height);
        URL.revokeObjectURL(objUrl);
        setData(url);
        render("done");
        setHint("");
      };
      img.onerror = function () {
        URL.revokeObjectURL(objUrl);
        setHint("Could not read that photo. Please try again.");
      };
      img.src = objUrl;
    }

    function reset() {
      stop();
      setData("");
      file.value = "";
      render("idle");
      setHint(useFile ? "This page isn't HTTPS, so your phone's camera app opens to take the photo." : "");
    }

    bOpen.onclick = open;
    bSnap.onclick = snap;
    bFile.onclick = function () { file.click(); };
    bRetake.onclick = function () { reset(); if (useFile) { file.click(); } else { open(); } };
    file.onchange = function () { fromFile(file.files[0]); };
    window.addEventListener("pagehide", stop);

    reset();
    return { reset: reset, stop: stop, getData: function () { return dataUrl; } };
  }
  window.FaceCapture = FaceCapture;
})();
