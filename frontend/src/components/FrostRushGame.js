// FrostRushGame.js
// Christmas Frost Rush — festive hanging banner at the top of the portal.
// Clicking it opens the game in a transparent popup over the dashboard.
//
// The player never signs in again: the portal's own session is handed to the
// game over postMessage, so their portal account IS their game account and
// their name appears on the company leaderboard.
//
// The game itself lives at  public/games/frost-rush/index.html  (same origin,
// so the token never leaves the portal). The 3.4 MB iframe is only mounted
// while the popup is open, so the dashboard stays light for everyone else.

import React, { useEffect, useRef, useState, useCallback } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { API_BASE_URL } from '../config/api';

const GAME_SRC = '/games/frost-rush/index.html';

// Festive window — the banner shows itself between these dates and then
// retires on its own. Change these two lines next season.
const SHOW_FROM = new Date('2026-12-01T00:00:00+05:30');
const SHOW_UNTIL = new Date('2027-01-05T23:59:59+05:30');

// The portal authenticates with  Bearer base64(JSON(user)) — the same scheme
// the rest of the dashboard uses. Encode UTF-8 safely so names with accents
// or non-Latin characters don't throw in btoa().
function portalToken(user) {
  try {
    const json = JSON.stringify(user);
    try {
      return btoa(unescape(encodeURIComponent(json)));   // UTF-8 safe
    } catch (e) {
      return btoa(json);                                  // plain ASCII fallback
    }
  } catch (e) {
    return null;
  }
}

// Cancel a teardown that hasn't happened yet; true if one was pending.
function cancelPending(rafRef, teardownRef) {
  let pending = false;
  if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = null; pending = true; }
  if (teardownRef.current) { clearTimeout(teardownRef.current); teardownRef.current = null; pending = true; }
  return pending;
}

// The game exposes window.frostRush.{suspend,resume}; same origin, so we can call it directly.
function gameCtl(frameRef, fn) {
  try {
    const w = frameRef.current && frameRef.current.contentWindow;
    if (w && w.frostRush && typeof w.frostRush[fn] === 'function') w.frostRush[fn]();
  } catch (e) { /* game not ready yet */ }
}

export default function FrostRushGame() {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);        // iframe mounted
  const [shown, setShown] = useState(false);      // popup visible
  const [dismissed, setDismissed] = useState(false);
  const frameRef = useRef(null);
  const teardownRef = useRef(null);
  const rafRef = useRef(null);


  // Open: cancel any pending teardown so a quick re-open reuses the game.
  const openGame = useCallback(() => {
    if (cancelPending(rafRef, teardownRef)) gameCtl(frameRef, 'resume');    // re-opened before teardown: wake the same game up
    setOpen(true);
    setShown(true);
  }, []);

  // Close in three steps. The game is a same-origin WebGL iframe, so it shares
  // the portal's main thread: unmounting it inside the click blocked the next
  // paint (the INP warning). Freeze the game, hide the popup, let the browser
  // paint, then tear the game down in a later task.
  const closeGame = useCallback(() => {
    gameCtl(frameRef, 'suspend');        // pause the run, stop its render loop and music right away
    setShown(false);
    cancelPending(rafRef, teardownRef);
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      teardownRef.current = setTimeout(() => {
        teardownRef.current = null;
        setOpen(false);
      }, 60);
    });
  }, []);

  useEffect(() => () => { cancelPending(rafRef, teardownRef); }, []);

  const now = new Date();
  const inSeason = now >= SHOW_FROM && now <= SHOW_UNTIL;

  /* ---------- hand the portal session to the game ---------- */
  const sendAuth = useCallback(() => {
    const win = frameRef.current && frameRef.current.contentWindow;
    if (!win) return;
    const token = user ? portalToken(user) : null;
    // same-origin iframe: the token stays on the portal's own origin
    win.postMessage(
      { type: 'FROST_RUSH_AUTH', token, apiBase: API_BASE_URL,
        name: user ? (user.name || user.email || null) : null },
      window.location.origin
    );
  }, [user]);

  useEffect(() => {
    if (!open) return;
    const onMessage = (e) => {
      const frameWin = frameRef.current && frameRef.current.contentWindow;
      if (e.source !== frameWin) return;                 // only our own iframe
      if (e.data && e.data.type === 'FROST_RUSH_READY') sendAuth();
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [open, sendAuth]);

  /* ---------- Esc to close, and don't let the page scroll behind ---------- */
  useEffect(() => {
    if (!shown) return;
    const onKey = (e) => { if (e.key === 'Escape') closeGame(); };
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = prev;
    };
  }, [shown, closeGame]);

  if (!inSeason) return null;

  const goFullscreen = () => {
    const el = frameRef.current;
    if (el && el.requestFullscreen) el.requestFullscreen().catch(() => {});
  };

  return (
    <>
      <style>{CSS}</style>

      {/* ---------- hanging banner, top centre ---------- */}
      {!dismissed && (
        <div className="fr-hang" aria-hidden={shown ? 'true' : 'false'}>
          <span className="fr-cord fr-cord-l" />
          <span className="fr-cord fr-cord-r" />
          <button className="fr-banner" onClick={openGame}
                  title="Play Christmas Frost Rush">
            <span className="fr-shimmer" />
            <span className="fr-snowcap" />
            <span className="fr-ico" role="img" aria-label="">🎄</span>
            <span className="fr-txt">
              <b>Christmas Frost Rush</b>
              <small>Play now &amp; climb the leaderboard</small>
            </span>
            <span className="fr-ico fr-ico-r" role="img" aria-label="">🎅</span>
            <span className="fr-play">▶</span>
          </button>
          <button className="fr-hide" onClick={() => setDismissed(true)}
                  title="Hide for now" aria-label="Hide banner">✕</button>
        </div>
      )}

      {/* ---------- transparent popup with the game ---------- */}
      {open && (
        <div className={shown ? 'fr-overlay' : 'fr-overlay fr-gone'}
             role="dialog" aria-label="Christmas Frost Rush" aria-hidden={!shown}>
          <div className="fr-flakes" aria-hidden="true">
            {Array.from({ length: 18 }).map((_, i) => (
              <i key={i} style={{
                left: `${(i * 5.6 + (i % 5) * 3) % 100}%`,
                animationDelay: `${(i % 7) * 0.8}s`,
                animationDuration: `${7 + (i % 5) * 1.6}s`,
                fontSize: `${10 + (i % 4) * 4}px`,
              }}>❄</i>
            ))}
          </div>

          <div className="fr-shell">
            <div className="fr-bar">
              <span className="fr-bar-t">🎄 Christmas Frost Rush</span>
              <span className="fr-bar-who">
                {user
                  ? `Playing as ${user.name || user.email}`
                  : 'Practice mode — sign in to be ranked'}
              </span>
              <span className="fr-bar-btns">
                <button className="fr-mini" onClick={goFullscreen} title="Fullscreen">⛶</button>
                <button className="fr-mini fr-close" onClick={closeGame}
                        title="Close (Esc)">✕</button>
              </span>
            </div>

            <iframe
              ref={frameRef}
              className="fr-frame"
              src={GAME_SRC}
              title="Christmas Frost Rush"
              allow="autoplay; fullscreen; gamepad"
              onLoad={sendAuth}
            />
          </div>
        </div>
      )}
    </>
  );
}

const CSS = `
/* ---------------- hanging banner ---------------- */
.fr-hang{position:fixed;top:0;left:50%;transform:translateX(-50%);z-index:9995;
  display:flex;align-items:flex-start;pointer-events:none;
  font-family:'Inter','Segoe UI',Tahoma,sans-serif;}
.fr-cord{position:absolute;top:0;width:2px;height:20px;
  background:linear-gradient(#d8e6f2,rgba(216,230,242,.25));}
.fr-cord-l{left:46px;} .fr-cord-r{right:46px;}

.fr-banner{pointer-events:auto;position:relative;margin-top:18px;cursor:pointer;
  display:flex;align-items:center;gap:11px;padding:9px 20px 11px;
  border-radius:0 0 18px 18px;border:1px solid rgba(255,255,255,.42);border-top:none;
  background:linear-gradient(135deg,rgba(11,61,46,.86),rgba(165,28,36,.86));
  backdrop-filter:blur(9px);-webkit-backdrop-filter:blur(9px);color:#fff;overflow:hidden;
  box-shadow:0 10px 26px rgba(0,0,0,.34), inset 0 1px 0 rgba(255,255,255,.3);
  transform-origin:50% 0;animation:frSwing 4.6s ease-in-out infinite;}
.fr-banner:hover{filter:brightness(1.12);}
@keyframes frSwing{0%,100%{transform:rotate(-1deg)}50%{transform:rotate(1deg)}}

/* snow sitting along the top edge */
.fr-snowcap{position:absolute;top:0;left:0;right:0;height:7px;pointer-events:none;
  background:radial-gradient(circle at 10% 100%,#fff 6px,transparent 7px),
             radial-gradient(circle at 30% 100%,#fff 7px,transparent 8px),
             radial-gradient(circle at 52% 100%,#fff 6px,transparent 7px),
             radial-gradient(circle at 74% 100%,#fff 7px,transparent 8px),
             radial-gradient(circle at 92% 100%,#fff 6px,transparent 7px),
             linear-gradient(#fff,#fff);
  opacity:.96;}
.fr-shimmer{position:absolute;top:0;left:-60%;width:42%;height:100%;pointer-events:none;
  background:linear-gradient(100deg,transparent,rgba(255,255,255,.4),transparent);
  animation:frSweep 4.2s ease-in-out infinite;}
@keyframes frSweep{0%{left:-60%}55%{left:115%}100%{left:115%}}
.fr-ico{font-size:19px;line-height:1;filter:drop-shadow(0 2px 3px rgba(0,0,0,.4));}
.fr-ico-r{animation:frBob 2.6s ease-in-out infinite;}
@keyframes frBob{0%,100%{transform:translateY(0)}50%{transform:translateY(-3px)}}
.fr-txt{display:flex;flex-direction:column;align-items:center;line-height:1.2;}
.fr-txt b{font-size:14.5px;font-weight:800;letter-spacing:.2px;
  text-shadow:0 1px 3px rgba(0,0,0,.4);}
.fr-txt small{font-size:10.5px;font-weight:600;opacity:.95;
  text-shadow:0 1px 2px rgba(0,0,0,.35);}
.fr-play{width:24px;height:24px;border-radius:50%;display:flex;align-items:center;
  justify-content:center;font-size:10px;background:rgba(255,255,255,.95);color:#a51c24;
  font-weight:900;box-shadow:0 2px 7px rgba(0,0,0,.3);}
.fr-hide{pointer-events:auto;align-self:flex-start;margin:20px 0 0 6px;width:20px;height:20px;
  border-radius:50%;border:1px solid rgba(255,255,255,.4);cursor:pointer;
  background:rgba(20,30,28,.5);color:#e8f1ee;font-size:9px;line-height:1;
  backdrop-filter:blur(4px);}
.fr-hide:hover{background:rgba(165,28,36,.75);}

/* ---------------- transparent game popup ---------------- */
.fr-overlay{position:fixed;inset:0;z-index:10100;display:flex;align-items:center;
  justify-content:center;padding:14px;
  background:radial-gradient(90% 70% at 50% 40%, rgba(10,26,45,.62), rgba(4,10,20,.82));
  backdrop-filter:blur(7px);-webkit-backdrop-filter:blur(7px);
  font-family:'Inter','Segoe UI',Tahoma,sans-serif;animation:frFade .35s ease-out both;}
@keyframes frFade{from{opacity:0}to{opacity:1}}
.fr-overlay.fr-gone{display:none;}
.fr-flakes{position:absolute;inset:0;overflow:hidden;pointer-events:none;}
.fr-flakes i{position:absolute;top:-6%;color:#fff;opacity:.75;font-style:normal;
  animation-name:frFall;animation-timing-function:linear;animation-iteration-count:infinite;}
@keyframes frFall{0%{transform:translateY(-10px) rotate(0)}
  100%{transform:translateY(106vh) rotate(360deg)}}

.fr-shell{position:relative;display:flex;flex-direction:column;
  width:min(560px,96vw);height:min(92vh,980px);border-radius:18px;overflow:hidden;
  border:1px solid rgba(255,255,255,.26);background:rgba(8,14,32,.55);
  box-shadow:0 30px 70px rgba(0,0,0,.6);
  animation:frPop .45s cubic-bezier(.2,1.1,.35,1) both;}
@keyframes frPop{from{opacity:0;transform:scale(.94) translateY(14px)}to{opacity:1;transform:none}}
.fr-bar{display:flex;align-items:center;gap:10px;padding:8px 10px 8px 14px;
  background:linear-gradient(135deg,rgba(11,61,46,.9),rgba(165,28,36,.9));
  border-bottom:1px solid rgba(255,255,255,.18);color:#fff;flex:none;}
.fr-bar-t{font-size:13px;font-weight:800;white-space:nowrap;}
.fr-bar-who{flex:1;min-width:0;font-size:11px;opacity:.9;text-align:center;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.fr-bar-btns{display:flex;gap:6px;flex:none;}
.fr-mini{width:28px;height:28px;border-radius:8px;cursor:pointer;color:#fff;font-size:12px;
  border:1px solid rgba(255,255,255,.35);background:rgba(255,255,255,.12);}
.fr-mini:hover{background:rgba(255,255,255,.26);}
.fr-close:hover{background:rgba(255,80,80,.55);}
.fr-frame{flex:1;width:100%;border:0;display:block;background:#0d1233;}

@media(max-width:640px){
  .fr-banner{padding:8px 13px 9px;gap:8px;}
  .fr-txt b{font-size:12.5px} .fr-txt small{display:none}
  .fr-cord-l{left:30px} .fr-cord-r{right:30px}
  .fr-overlay{padding:0}
  .fr-shell{width:100vw;height:100dvh;border-radius:0;border:none;}
}
@media(prefers-reduced-motion:reduce){
  .fr-banner,.fr-shimmer,.fr-ico-r,.fr-shell,.fr-flakes i{animation:none!important}
  .fr-flakes{display:none}
}
`;
