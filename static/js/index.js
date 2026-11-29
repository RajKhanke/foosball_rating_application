document.addEventListener("DOMContentLoaded", function () {
  const selects = document.querySelectorAll(".player-select");

  function updateOptions() {
    const chosen = Array.from(selects).map(s => s.value).filter(v => v !== "");
    selects.forEach(select => {
      const currentVal = select.value;
      Array.from(select.options).forEach(opt => {
        if (!opt.value) return;
        opt.disabled = (chosen.includes(opt.value) && opt.value !== currentVal);
      });
    });
  }

  selects.forEach(s => s.addEventListener("change", updateOptions));
  updateOptions();

  // View Computation Modal Logic
  const matchBreakdowns = JSON.parse(document.getElementById("match-breakdowns").textContent);
  const compModal = document.getElementById("comp-modal");
  const compBody = document.getElementById("comp-modal-body");
  const closeCompBtn = document.getElementById("close-comp-btn");

  function fmtSign(num) {
    return (num >= 0 ? "+" : "") + num.toFixed(1);
  }

  function calcRow(label, why, factor, running) {
    const neutral = Math.abs(factor - 1) < 0.0005;
    const fColor = neutral ? "var(--muted)" : (factor > 1 ? "var(--win)" : "#fbbf24");
    return `
      <div class="calc-row">
        <div class="calc-what"><b>${label}</b><div class="calc-why">${why}</div></div>
        <div class="calc-factor" style="color:${fColor};">× ${factor.toFixed(2)}</div>
        <div class="calc-run">${running.toFixed(1)}</div>
      </div>`;
  }

  document.querySelectorAll(".view-comp-btn").forEach(btn => {
    btn.addEventListener("click", function () {
      const data = matchBreakdowns[btn.dataset.matchId];
      if (!data) return;

      let html = `
        <div class="comp-summary-box">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px;">
            <span><b style="color:#38bdf8; font-size:1rem;">Final Score: ${data.score}</b> (${data.winner} Won)</span>
            <span style="color:var(--muted); font-size:0.78rem;">Score Margin Bonus: <b style="color:#fff;">${data.margin_mult.toFixed(2)}×</b></span>
          </div>
          <div class="comp-teams-row">
            <div class="comp-team-pill" style="border-left:4px solid var(--team1-white);">
              <div><b>⚪ Team White</b></div>
              <div style="color:var(--muted); margin-top:2px;">Team Avg Rating: <b style="color:#fff;">${fmtSign(data.white_avg)}</b></div>
              <div style="color:var(--muted);">Team Win Chance: <b style="color:#38bdf8;">${data.white_pct}%</b></div>
            </div>
            <div class="comp-team-pill" style="border-left:4px solid var(--team2-yellow);">
              <div><b>🟡 Team Yellow</b></div>
              <div style="color:var(--muted); margin-top:2px;">Team Avg Rating: <b style="color:#fff;">${fmtSign(data.yellow_avg)}</b></div>
              <div style="color:var(--muted);">Team Win Chance: <b style="color:#facc15;">${data.yellow_pct}%</b></div>
            </div>
          </div>
        </div>
      `;

      data.players.forEach(pl => {
        const deltaColor = pl.delta >= 0 ? "var(--win)" : "var(--loss)";
        const teamIcon = pl.team === "White" ? "⚪" : "🟡";
        const outcomeBadge = pl.won
          ? `<span style="color:var(--win); font-weight:700;">WON</span>`
          : `<span style="color:var(--loss); font-weight:700;">LOST</span>`;
        // Running totals for the step-by-step math
        const surprise = pl.outcome - pl.exp_eff;
        const base0 = pl.k_val * surprise;
        const run1 = base0 * pl.margin_mult;
        const run2 = run1 * pl.f_pair;
        const run3 = run2 * pl.f_role;
        const run4 = run3 * pl.f_newcomer;
        const run5 = run4 * pl.f_form;

        html += `
          <div class="comp-player-card">
            <div class="comp-player-head">
              <div>
                <b>${teamIcon} ${pl.name}</b>
                <span style="color:var(--muted); font-size:0.78rem;">· ${pl.role} · Match #${pl.match_num}</span>
              </div>
              <div>${outcomeBadge}</div>
            </div>
            ${pl.idle_note ? `<div class="calc-note">⏳ ${pl.idle_note}</div>` : ""}

            <div class="calc-step">
              <div class="calc-step-title">Step 1 · Where you started</div>
              <div class="calc-step-body">Your rating before this game was <b>${fmtSign(pl.pre_rating)} pts</b>. This was your game number <b>${pl.match_num}</b>.${pl.match_num === 1 && pl.pre_rating !== 0 ? " That starting value is your normalized score carried over from last month." : ""}</div>
            </div>

            <div class="calc-step">
              <div class="calc-step-title">Step 2 · What did the game expect?</div>
              <div class="calc-step-body">
                Based on ratings, your <b>team</b> had a <b>${pl.team_win_pct}%</b> chance and <b>you personally</b> had <b>${pl.personal_win_pct}%</b>.<br>
                Average of the two → the game expected you to win <b>${pl.blended_win_pct}%</b> of the time.
              </div>
            </div>

            <div class="calc-step">
              <div class="calc-step-title">Step 3 · Did you beat that expectation?</div>
              <div class="calc-step-body">
                ${pl.won ? "You <b>won</b>, which counts as <b>100%</b>." : "You <b>lost</b>, which counts as <b>0%</b>."}<br>
                <span class="calc-math">${(pl.outcome * 100).toFixed(0)}% − ${pl.blended_win_pct}% = <b style="color:${surprise >= 0 ? "var(--win)" : "var(--loss)"};">${surprise >= 0 ? "+" : ""}${surprise.toFixed(3)}</b></span>
                <span class="calc-hint">${surprise >= 0 ? "Better than expected → you gain points. A bigger upset = more points." : "Worse than expected → you lose points. A bigger upset loss = more points lost."}</span>
              </div>
            </div>

            <div class="calc-step">
              <div class="calc-step-title">Step 4 · Points at stake (starting amount)</div>
              <div class="calc-step-body">
                Newer players move faster, so the base swing for someone with ${pl.prior_games} earlier game(s) is <b>${pl.base_k}</b>.
                ${pl.comeback > 1 ? `<br>Coming back after time away adds a <b>${pl.comeback.toFixed(2)}×</b> speed-up.` : ""}
                <br><span class="calc-math">${pl.k_val.toFixed(1)} × ${surprise.toFixed(3)} = <b>${base0.toFixed(1)} pts</b></span>
              </div>
            </div>

            <div class="calc-step">
              <div class="calc-step-title">Step 5 · Fairness adjustments (each one multiplies the total)</div>
              <div class="calc-table">
                <div class="calc-row calc-row-head">
                  <div>Adjustment</div><div style="text-align:right;">Multiplier</div><div style="text-align:right;">Running total</div>
                </div>
                <div class="calc-row">
                  <div class="calc-what"><b>Starting amount</b><div class="calc-why">From Step 4</div></div>
                  <div class="calc-factor" style="color:var(--muted);">—</div>
                  <div class="calc-run">${base0.toFixed(1)}</div>
                </div>
                ${calcRow("Score margin", data.score + (pl.margin_mult > 1 ? " — a bigger win counts more" : (pl.margin_mult < 1 ? " — a close game counts less" : " — standard margin")), pl.margin_mult, run1)}
                ${calcRow("Same partner", pl.pair_text, pl.f_pair, run2)}
                ${calcRow("Position balance", pl.role_text, pl.f_role, run3)}
                ${calcRow("Opponent experience", pl.newcomer_text, pl.f_newcomer, run4)}
                ${calcRow("Hot form", pl.form_text, pl.f_form, run5)}
              </div>
            </div>

            <div class="calc-step">
              <div class="calc-step-title">Step 6 · How much do we trust your rating yet?</div>
              <div class="calc-step-body">
                After this game you have played <b>${pl.match_num}</b> game(s), so only <b>${pl.conf_pct}%</b> of the change is applied (fewer games = smaller moves).<br>
                <span class="calc-math">${run5.toFixed(1)} × ${pl.conf_pct}% = <b style="color:${deltaColor};">${fmtSign(pl.delta)} pts</b></span>
              </div>
            </div>

            <div class="comp-final-bar">
              <span style="color:var(--muted); font-weight:500;">Final: ${fmtSign(pl.pre_rating)} ${pl.delta >= 0 ? "+" : "−"} ${Math.abs(pl.delta).toFixed(1)} = <b style="color:#fff;">${fmtSign(pl.post_rating)} pts</b></span>
              <span style="color:${deltaColor}; font-size:0.95rem;">${fmtSign(pl.delta)} pts</span>
            </div>
          </div>
        `;
      });

      compBody.innerHTML = html;
      compModal.classList.add("open");
    });
  });

  closeCompBtn.addEventListener("click", () => compModal.classList.remove("open"));
  compModal.addEventListener("click", (e) => {
    if (e.target === compModal) compModal.classList.remove("open");
  });

  // Random Draw Modal Logic
  const modal = document.getElementById("draw-modal");
  const openBtn = document.getElementById("open-draw-btn");
  const closeBtn = document.getElementById("close-draw-btn");
  const inputs = Array.from(document.querySelectorAll(".draw-name-input"));
  const chips = Array.from(document.querySelectorAll(".player-chip"));
  const errorBox = document.getElementById("draw-error");
  const resultBox = document.getElementById("draw-result");
  const runBtn = document.getElementById("run-draw-btn");
  const reshuffleBtn = document.getElementById("reshuffle-draw-btn");
  const clearBtn = document.getElementById("clear-draw-btn");
  const applyBtn = document.getElementById("apply-draw-btn");

  let lastDraw = null;

  function normalizeStr(str) {
    return str.trim().replace(/\s+/g, " ").toLowerCase();
  }

  function syncChips() {
    const currentNorms = inputs.map(i => normalizeStr(i.value)).filter(Boolean);
    chips.forEach(chip => {
      const chipNorm = normalizeStr(chip.dataset.name);
      chip.classList.toggle("selected", currentNorms.includes(chipNorm));
    });
  }

  chips.forEach(chip => {
    chip.addEventListener("click", function () {
      const name = chip.dataset.name;
      const norm = normalizeStr(name);
      const existingIdx = inputs.findIndex(i => normalizeStr(i.value) === norm);
      if (existingIdx !== -1) {
        inputs[existingIdx].value = "";
      } else {
        const emptyIdx = inputs.findIndex(i => i.value.trim() === "");
        if (emptyIdx !== -1) {
          inputs[emptyIdx].value = name;
        }
      }
      syncChips();
    });
  });

  inputs.forEach(inp => inp.addEventListener("input", syncChips));

  function performDraw() {
    const cleaned = inputs.map(i => i.value.trim().replace(/\s+/g, " ")).filter(Boolean);
    const uniqueNorms = new Set(cleaned.map(normalizeStr));
    if (cleaned.length !== 4 || uniqueNorms.size !== 4) {
      errorBox.style.display = "block";
      resultBox.classList.remove("visible");
      return;
    }
    errorBox.style.display = "none";

    const pool = [...cleaned];
    for (let i = pool.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [pool[i], pool[j]] = [pool[j], pool[i]];
    }

    lastDraw = {
      t1_def: pool[0],
      t1_atk: pool[1],
      t2_def: pool[2],
      t2_atk: pool[3]
    };

    document.getElementById("res-t1-def").textContent = lastDraw.t1_def;
    document.getElementById("res-t1-atk").textContent = lastDraw.t1_atk;
    document.getElementById("res-t2-def").textContent = lastDraw.t2_def;
    document.getElementById("res-t2-atk").textContent = lastDraw.t2_atk;

    const s1d = document.getElementById("t1_def");
    if (s1d) {
      const validValues = new Set(Array.from(s1d.options).map(o => o.value).filter(Boolean));
      const allRegistered = Object.values(lastDraw).every(n => validValues.has(normalizeStr(n)));
      applyBtn.style.display = allRegistered ? "block" : "none";
    } else {
      applyBtn.style.display = "none";
    }

    resultBox.classList.add("visible");
  }

  openBtn.addEventListener("click", () => modal.classList.add("open"));
  closeBtn.addEventListener("click", () => modal.classList.remove("open"));
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.classList.remove("open");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      modal.classList.remove("open");
      compModal.classList.remove("open");
    }
  });

  runBtn.addEventListener("click", performDraw);
  reshuffleBtn.addEventListener("click", performDraw);

  clearBtn.addEventListener("click", () => {
    inputs.forEach(i => i.value = "");
    errorBox.style.display = "none";
    resultBox.classList.remove("visible");
    lastDraw = null;
    syncChips();
  });

  applyBtn.addEventListener("click", () => {
    if (!lastDraw) return;
    const fields = {
      t1_def: normalizeStr(lastDraw.t1_def),
      t1_atk: normalizeStr(lastDraw.t1_atk),
      t2_def: normalizeStr(lastDraw.t2_def),
      t2_atk: normalizeStr(lastDraw.t2_atk)
    };
    Object.entries(fields).forEach(([id, val]) => {
      const el = document.getElementById(id);
      if (el) el.value = val;
    });
    updateOptions();
    modal.classList.remove("open");
    const card = document.getElementById("record-match-card");
    if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
  });
});
