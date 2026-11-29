var CFG = JSON.parse(document.getElementById("verify-config").textContent);
var VERIFY_URL = CFG.verify_url;
var TEAMS = CFG.teams;
var MAX_ATTEMPTS = CFG.max_attempts;
var busy = false;

var msg = document.getElementById("msg");
var verifyBtn = document.getElementById("verify-btn");
var teamsEl = document.getElementById("teams");
var cap = FaceCapture(document.getElementById("capture"), {
  onChange: function (url) { verifyBtn.disabled = busy || !url; }
});

function say(text, cls) { msg.textContent = text || ""; msg.className = cls || "info"; }
function currentIndex() {
  for (var i = 0; i < TEAMS.length; i++) { if (!TEAMS[i].verified) { return i; } }
  return -1;
}
function facesHtml(team) {
  return team.players.map(function (p) {
    return p.has_photo
      ? '<img src="/face/' + encodeURIComponent(p.canonical) + '" alt="">'
      : '<div class="ph">' + p.name.charAt(0) + '</div>';
  }).join("");
}
function namesText(team) {
  return team.players.map(function (p) { return p.name + " (" + p.role.charAt(0) + ")"; }).join(" & ");
}
function icon(team) { return team.team === "White" ? "\u26AA" : "\uD83D\uDFE1"; }

function renderTeams() {
  var cur = currentIndex();
  teamsEl.innerHTML = "";
  TEAMS.forEach(function (t, i) {
    var d = document.createElement("div");
    d.className = "team" + (t.verified ? " done" : (i === cur ? " active" : ""));
    d.innerHTML =
      '<div class="faces">' + facesHtml(t) + '</div>' +
      '<div class="info"><b>' + icon(t) + ' Team ' + t.team + '</b>' +
      '<div class="meta">' + namesText(t) + '</div></div>' +
      '<div class="state">' + (t.verified ? "\u2705 Verified" : (i === cur ? "Next" : "Waiting")) + '</div>';
    teamsEl.appendChild(d);
  });

  var card = document.getElementById("active-card");
  if (cur === -1) { card.style.display = "none"; return; }
  var t = TEAMS[cur];
  document.getElementById("active-faces").innerHTML = facesHtml(t);
  document.getElementById("active-title").textContent =
    "Step " + (cur + 1) + " of " + TEAMS.length + ": " + icon(t) + " Team " + t.team;
  document.getElementById("active-sub").textContent =
    namesText(t) + " \u2014 stand shoulder to shoulder, both faces towards the camera, then take ONE photo.";
}

verifyBtn.addEventListener("click", function () {
  var cur = currentIndex();
  var image = cap.getData();
  if (cur === -1 || !image || busy) { return; }
  busy = true;
  verifyBtn.disabled = true;
  verifyBtn.textContent = "Checking both faces...";
  say("Checking the team photo against both profiles...", "info");

  fetch(VERIFY_URL + encodeURIComponent(TEAMS[cur].key), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image: image })
  }).then(function (r) { return r.json(); }).then(function (res) {
    busy = false;
    verifyBtn.textContent = "Verify this team";
    if (res.fatal) {
      say(res.message, "err");
      setTimeout(function () { window.location = res.redirect || "/"; }, 1800);
      return;
    }
    if (!res.ok) {
      var left = (res.attempts_left !== undefined) ? " (" + res.attempts_left + " of " + MAX_ATTEMPTS + " tries left)" : "";
      say(res.message + left, "err");
      cap.reset();
      return;
    }
    TEAMS[cur].verified = true;
    cap.reset();
    if (res.done) {
      say("\u2705 " + res.message, "ok");
      renderTeams();
      setTimeout(function () { window.location = res.redirect || "/"; }, 1200);
      return;
    }
    say("\u2705 " + res.message + " Now the other team.", "ok");
    renderTeams();
  }).catch(function () {
    busy = false;
    verifyBtn.textContent = "Verify this team";
    verifyBtn.disabled = !cap.getData();
    say("Network problem. Check the connection and try again.", "err");
  });
});

renderTeams();
say("Take one live photo with both teammates, then tap Verify.", "info");
