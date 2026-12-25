// FrostRushWinners.js
// Christmas 2026 announcement: the Frost Rush game has ended and this popup shows
// the top three runners every time someone opens or refreshes the portal.
//
//  * A card over the portal (the portal behind is blurred), with the Frost Rush
//    game's own title art as its background
//  * The three champions in their festive outfits, animated (the winner hops and
//    waves her trophy, silver waves, bronze sways), on gold / silver / bronze podiums
//  * "Jingle Bells" plays while the popup is open (mute button in the corner)
//  * Final top 3 come from the Frost Rush leaderboard, which is frozen now that
//    the backend stopped taking scores
//  * "Continue to Portal" closes it; a slim tab at the top opens it again
//  * Retires on its own after SHOW_UNTIL (the hall of champions keeps the result)

import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { API_BASE_URL } from '../config/api';
import { createJingleMusic } from './jingleMusic';

const SHOW_UNTIL = new Date('2027-01-10T23:59:59+05:30');
const ART = `${process.env.PUBLIC_URL || ''}/festive/xmas`;
const MUTE_KEY = 'stc_xmas_music_muted';

const MEDALS = {
  1: { label: 'Gold',   top: '#ffe38a', mid: '#f2c230', deep: '#b8870f', h: 104 },
  2: { label: 'Silver', top: '#f1f4f7', mid: '#c9d0d8', deep: '#8d97a3', h: 80 },
  3: { label: 'Bronze', top: '#f2c39b', mid: '#d68b55', deep: '#97552a', h: 66 },
};

function portalToken(user) {
  try {
    const json = JSON.stringify(user);
    try { return btoa(unescape(encodeURIComponent(json))); } catch (e) { return btoa(json); }
  } catch (e) { return null; }
}

const fmt = (n) => (Number(n) || 0).toLocaleString('en-IN');

function readMuted() {
  try { return window.localStorage.getItem(MUTE_KEY) === '1'; } catch (e) { return false; }
}
function saveMuted(v) {
  try { window.localStorage.setItem(MUTE_KEY, v ? '1' : '0'); } catch (e) { /* private mode */ }
}

/* The three characters. Each moving arm is its own transparent layer that rotates
   around the elbow (pivots are in % of the image). */
function Champion({ rank }) {
  if (rank === 1) {
    return (
      <div className="xw-char xw-c1">
        <div className="xw-glow" />
        <img className="xw-layer" src={`${ART}/gold_base.webp`} alt="" />
        <img className="xw-layer xw-trophy" src={`${ART}/gold_trophy.webp`} alt="" />
        <img className="xw-layer xw-wave1" src={`${ART}/gold_wave.webp`} alt="" />
        <i className="xw-spark" style={{ left: '47%', top: '50%' }} />
        <i className="xw-spark xw-sp2" style={{ left: '12%', top: '9%' }} />
      </div>
    );
  }
  if (rank === 2) {
    return (
      <div className="xw-char xw-c2">
        <img className="xw-layer" src={`${ART}/silver_base.webp`} alt="" />
        <img className="xw-layer xw-wave2" src={`${ART}/silver_wave.webp`} alt="" />
        <i className="xw-spark" style={{ left: '84%', top: '29%' }} />
      </div>
    );
  }
  return (
    <div className="xw-char xw-c3">
      <img className="xw-layer" src={`${ART}/bronze.webp`} alt="" />
      <i className="xw-spark" style={{ left: '42%', top: '47%' }} />
    </div>
  );
}

export default function FrostRushWinners() {
  const { user } = useAuth();
  const [open, setOpen] = useState(true);
  const [state, setState] = useState({ status: 'loading', winners: [], players: 0, levels: 5 });
  const [muted, setMuted] = useState(readMuted);
  const [needTap, setNeedTap] = useState(false);
  const musicRef = useRef(null);

  // load once per signed-in person, not on every re-render of the auth context
  const userRef = useRef(user);
  userRef.current = user;
  const who = user ? (user.email || user.id || user.name || 'me') : null;
  const active = !!who && Date.now() <= SHOW_UNTIL.getTime();

  const load = useCallback(async () => {
    if (!who) return;
    const token = portalToken(userRef.current);
    try {
      const r = await fetch(`${API_BASE_URL}/api/games/frost-rush/leaderboard?limit=3`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      setState({
        status: 'ok',
        winners: (d.entries || []).slice(0, 3),
        players: d.total_players || 0,
        levels: (d.levels && d.levels.length) || 5,
      });
    } catch (e) {
      setState((s) => ({ ...s, status: 'error' }));
    }
  }, [who]);
  useEffect(() => { if (active) load(); }, [active, load]);

  // music: plays while the popup is open. Browsers only allow sound after the person
  // has clicked or typed on the page, so if it is blocked it starts on the first tap.
  useEffect(() => {
    if (!active || !open) return undefined;
    const music = createJingleMusic();
    musicRef.current = music;
    music.setMuted(readMuted());
    const off = music.onState((st) => setNeedTap(st === 'suspended'));
    music.start();
    const kick = () => { music.start(); };
    window.addEventListener('pointerdown', kick, true);
    window.addEventListener('keydown', kick, true);
    return () => {
      window.removeEventListener('pointerdown', kick, true);
      window.removeEventListener('keydown', kick, true);
      off();
      music.stop();
      musicRef.current = null;
      setNeedTap(false);
    };
  }, [active, open]);

  const toggleMute = () => {
    const v = !muted;
    setMuted(v);
    saveMuted(v);
    if (musicRef.current) { musicRef.current.setMuted(v); musicRef.current.start(); }
  };

  // Escape closes; the page behind doesn't scroll while the popup is open
  useEffect(() => {
    if (!active || !open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = prev; };
  }, [active, open]);

  if (!active) return null;

  if (!open) {
    return (
      <>
        <style>{CSS}</style>
        <button className="xw-reopen" onClick={() => setOpen(true)}>
          🏆 <b>Christmas Championship</b> <small>Frost Rush winners</small>
        </button>
      </>
    );
  }

  const { status, winners, players, levels } = state;
  const order = [2, 1, 3];

  return (
    <div className="xw-overlay" role="dialog" aria-modal="true" aria-label="Christmas Frost Rush winners"
         onClick={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
      <style>{CSS}</style>

      <div className="xw-card">
        <div className="xw-bg" style={{ backgroundImage: `url(${ART}/frost_bg.webp)` }} />
        <div className="xw-shade" />
        <div className="xw-lights" aria-hidden="true">
          {Array.from({ length: 22 }).map((_, i) => <i key={i} style={{ animationDelay: `${(i % 4) * 0.35}s` }} />)}
        </div>
        <div className="xw-fx" aria-hidden="true">
          {Array.from({ length: 38 }).map((_, i) => {
            const snow = i % 3 !== 0;
            return (
              <i key={i} className={snow ? 'xw-snow' : 'xw-conf'} style={{
                left: `${(i * 2.7 + (i % 9) * 3.3) % 100}%`,
                animationDelay: `${(i % 12) * 0.5}s`,
                animationDuration: `${(snow ? 6.5 : 4.6) + (i % 5) * 0.8}s`,
                background: snow ? '#fff' : ['#ffd24a', '#e63946', '#2fbf71', '#ffffff', '#f4a261'][i % 5],
                width: snow ? `${3 + (i % 4) * 2}px` : undefined,
                height: snow ? `${3 + (i % 4) * 2}px` : undefined,
              }} />
            );
          })}
        </div>
        <div className="xw-burst" aria-hidden="true" />

        <button className="xw-x" onClick={() => setOpen(false)} aria-label="Close">✕</button>
        <button className="xw-sound" onClick={toggleMute} aria-label={muted ? 'Play music' : 'Mute music'}
                title={muted ? 'Play music' : 'Mute music'}>
          {muted ? '🔇' : '🔊'}
        </button>
        {needTap && !muted && <div className="xw-tap">🎵 Tap anywhere to play the music</div>}

        <div className="xw-inner">
          <div className="xw-banner">
            <span className="xw-holly">🎄</span>
            <span className="xw-btxt">Christmas Championship</span>
            <span className="xw-holly">🎄</span>
          </div>
          <div className="xw-sub">
            Frost Rush 2026 · the game is over{players ? ` · ${fmt(players)} players` : ''}
          </div>

          <div className="xw-podiums">
            {order.map((rank) => {
              const w = winners.find((x) => x.rank === rank);
              const m = MEDALS[rank];
              return (
                <div key={rank} className={`xw-slot xw-r${rank}`}>
                  <Champion rank={rank} />
                  <div className="xw-plinth" style={{ height: m.h,
                       background: `linear-gradient(180deg, ${m.top}, ${m.mid} 45%, ${m.deep})` }}>
                    <div className="xw-garland" />
                    <span className="xw-bow">🎀</span>
                    <div className="xw-rank">{rank}</div>
                    <div className="xw-mlabel">{m.label}</div>
                  </div>
                  <div className="xw-name">
                    {w ? w.name : status === 'loading' ? 'Loading…' : status === 'error' ? 'Results loading' : '—'}
                  </div>
                  {w && w.department && <div className="xw-dept">{w.department}</div>}
                  {w && (
                    <div className="xw-stats">
                      🎁 {fmt(w.gifts)} · ⭐ {fmt(w.best_score)}
                      <br />
                      {w.finished ? `All ${levels} levels cleared 🏁` : `Reached level ${w.at_level} of ${levels}`}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {status === 'error' && (
            <button className="xw-retry" onClick={load}>Couldn't load the results — tap to try again</button>
          )}

          <div className="xw-foot">Merry Christmas &amp; a Happy New Year 2027! 🎅 · Team ShowTime Consulting</div>
          <button className="xw-close" onClick={() => setOpen(false)}>Continue to Portal</button>
        </div>
      </div>
    </div>
  );
}

const CSS = `
.xw-overlay{position:fixed;inset:0;z-index:10040;display:flex;align-items:flex-start;justify-content:center;
  overflow-y:auto;padding:18px 14px;background:rgba(6,14,32,.45);
  -webkit-backdrop-filter:blur(9px) saturate(1.05);backdrop-filter:blur(9px) saturate(1.05);
  font-family:'Inter','Segoe UI',Tahoma,sans-serif;animation:xwFade .4s ease-out both;}
@keyframes xwFade{from{opacity:0}to{opacity:1}}
.xw-card{position:relative;margin:auto;width:min(1000px,96vw);border-radius:24px;overflow:hidden;
  border:3px solid #f2c230;box-shadow:0 0 0 6px rgba(242,194,48,.18),0 30px 80px rgba(0,0,0,.6);
  animation:xwPop .6s cubic-bezier(.2,1.25,.35,1) both;}
@keyframes xwPop{from{opacity:0;transform:scale(.86) translateY(24px)}to{opacity:1;transform:none}}
.xw-bg{position:absolute;inset:-6px;background-size:cover;background-position:center 38%;filter:blur(1.2px);
  animation:xwKen 26s ease-in-out infinite alternate;}
@keyframes xwKen{from{transform:scale(1.04)}to{transform:scale(1.14) translateY(-1.5%)}}
.xw-shade{position:absolute;inset:0;background:
  linear-gradient(180deg,rgba(10,18,48,.55) 0%,rgba(10,18,48,.25) 30%,rgba(10,18,48,.45) 62%,rgba(6,10,28,.92) 100%);}
/* string of lights across the top */
.xw-lights{position:absolute;left:0;right:0;top:0;height:26px;display:flex;justify-content:space-around;z-index:3;
  background:radial-gradient(120% 60px at 50% -30px,transparent 60%,rgba(0,0,0,0) 61%);}
.xw-lights::before{content:'';position:absolute;left:-2%;right:-2%;top:-26px;height:46px;border-radius:50%;
  border-bottom:2px solid rgba(40,60,30,.9);}
.xw-lights i{position:relative;top:13px;width:9px;height:13px;border-radius:50% 50% 45% 45%;
  animation:xwBulb 1.4s steps(1) infinite;}
.xw-lights i:nth-child(4n+1){background:#ff4d4d;color:#ff4d4d}
.xw-lights i:nth-child(4n+2){background:#ffd34a;color:#ffd34a}
.xw-lights i:nth-child(4n+3){background:#41e07a;color:#41e07a}
.xw-lights i:nth-child(4n){background:#4dc3ff;color:#4dc3ff}
@keyframes xwBulb{0%{opacity:1;box-shadow:0 0 10px 2px currentColor}50%{opacity:.3;box-shadow:none}}
.xw-burst{position:absolute;left:50%;top:45%;width:10px;height:10px;border-radius:50%;pointer-events:none;z-index:2;
  transform:translate(-50%,-50%);background:radial-gradient(circle,rgba(255,240,180,.95),rgba(255,210,80,.35) 40%,transparent 70%);
  animation:xwBurst 1.6s ease-out both;}
@keyframes xwBurst{0%{width:10px;height:10px;opacity:1}100%{width:220%;height:220%;opacity:0}}
.xw-fx{position:absolute;inset:0;overflow:hidden;pointer-events:none;z-index:2;}
.xw-fx i{position:absolute;top:-14px;animation-name:xwFall;animation-timing-function:linear;animation-iteration-count:infinite;}
.xw-snow{border-radius:50%;opacity:.9;}
.xw-conf{width:7px;height:12px;border-radius:2px;opacity:.9;}
@keyframes xwFall{0%{transform:translateY(-20px) translateX(0) rotate(0)}50%{transform:translateY(420px) translateX(16px) rotate(320deg)}
  100%{transform:translateY(860px) translateX(-10px) rotate(680deg)}}
.xw-x,.xw-sound{position:absolute;top:16px;z-index:6;width:38px;height:38px;border-radius:50%;cursor:pointer;
  border:2px solid rgba(255,255,255,.85);color:#fff;font-size:15px;display:flex;align-items:center;justify-content:center;}
.xw-x{right:16px;background:rgba(200,30,45,.92);}
.xw-sound{right:62px;background:rgba(20,40,80,.75);font-size:16px;}
.xw-x:hover,.xw-sound:hover,.xw-close:hover{filter:brightness(1.12);}
.xw-tap{position:absolute;top:22px;left:16px;z-index:6;padding:5px 12px;border-radius:999px;font-size:12px;font-weight:700;
  color:#fff;background:rgba(20,40,80,.8);animation:xwPulse 1.6s ease-in-out infinite;}
.xw-inner{position:relative;z-index:4;text-align:center;padding:34px 18px 22px;}
.xw-banner{display:inline-flex;align-items:center;gap:10px;padding:9px 26px;border-radius:12px;
  background:linear-gradient(180deg,#fff8e8,#f3e2bd);border:3px solid #b8222c;
  box-shadow:0 6px 0 #8f1820,0 12px 28px rgba(0,0,0,.45);transform:perspective(600px) rotateX(8deg);
  animation:xwBanner .8s cubic-bezier(.2,1.3,.35,1) .15s both, xwSway 4s ease-in-out 1s infinite;}
@keyframes xwBanner{from{opacity:0;transform:perspective(600px) rotateX(70deg) translateY(-30px)}to{opacity:1;transform:perspective(600px) rotateX(8deg)}}
@keyframes xwSway{0%,100%{transform:perspective(600px) rotateX(8deg) rotate(-1deg)}50%{transform:perspective(600px) rotateX(8deg) rotate(1deg)}}
.xw-btxt{font-family:'Georgia','Times New Roman',serif;font-size:clamp(20px,3.6vw,36px);font-weight:900;color:#c0202b;
  text-transform:uppercase;letter-spacing:1px;text-shadow:0 1px 0 #fff;}
.xw-holly{font-size:clamp(18px,2.8vw,26px);}
.xw-sub{margin-top:12px;font-size:clamp(11px,1.6vw,14px);font-weight:800;letter-spacing:1.6px;text-transform:uppercase;
  color:#ffe9a8;text-shadow:0 2px 8px rgba(0,0,0,.7);}
.xw-podiums{display:flex;align-items:flex-end;justify-content:center;gap:clamp(6px,2vw,26px);margin-top:10px;}
.xw-slot{display:flex;flex-direction:column;align-items:center;width:clamp(110px,24vw,250px);
  animation:xwRise .9s cubic-bezier(.2,1.2,.35,1) both;}
.xw-r1{animation-delay:.45s;z-index:2} .xw-r2{animation-delay:.7s} .xw-r3{animation-delay:.9s}
@keyframes xwRise{from{opacity:0;transform:translateY(60px) scale(.9)}to{opacity:1;transform:none}}
.xw-char{position:relative;margin-bottom:-6px;filter:drop-shadow(0 10px 12px rgba(0,0,0,.45));transform-origin:50% 100%;}
.xw-c1{height:clamp(170px,37vh,330px);aspect-ratio:378/640;animation:xwHop 3.6s ease-in-out infinite 1.4s;}
.xw-c2{height:clamp(150px,32vh,290px);aspect-ratio:322/640;animation:xwBob 2.8s ease-in-out infinite;}
.xw-c3{height:clamp(150px,32vh,290px);aspect-ratio:297/640;animation:xwRock 3.2s ease-in-out infinite;}
.xw-layer{position:absolute;inset:0;width:100%;height:100%;display:block;user-select:none;pointer-events:none;}
.xw-trophy{transform-origin:16.7% 38.8%;animation:xwTrophy 1.5s ease-in-out infinite alternate;}
.xw-wave1{transform-origin:82.5% 46.3%;animation:xwWave1 .55s ease-in-out infinite alternate;}
.xw-wave2{transform-origin:18.6% 46.9%;animation:xwWave2 .6s ease-in-out infinite alternate;}
@keyframes xwTrophy{from{transform:rotate(-5deg)}to{transform:rotate(4deg)}}
@keyframes xwWave1{from{transform:rotate(-11deg)}to{transform:rotate(9deg)}}
@keyframes xwWave2{from{transform:rotate(9deg)}to{transform:rotate(-9deg)}}
@keyframes xwHop{0%,58%,100%{transform:translateY(0) scale(1)}64%{transform:translateY(0) scale(1.04,.95)}
  74%{transform:translateY(-22px) scale(.98,1.03)}84%{transform:translateY(0) scale(1.03,.97)}90%{transform:translateY(-4px)}}
@keyframes xwBob{0%,100%{transform:translateY(0) rotate(-1deg)}50%{transform:translateY(-6px) rotate(1deg)}}
@keyframes xwRock{0%,100%{transform:rotate(-2deg)}50%{transform:rotate(2deg) translateY(-4px)}}
.xw-glow{position:absolute;left:-20%;right:-20%;top:-6%;bottom:10%;border-radius:50%;
  background:radial-gradient(closest-side,rgba(255,220,120,.55),rgba(255,200,80,.18) 60%,transparent);
  animation:xwPulse 2.4s ease-in-out infinite;}
@keyframes xwPulse{0%,100%{opacity:.65}50%{opacity:1}}
.xw-spark{position:absolute;width:16px;height:16px;margin:-8px 0 0 -8px;pointer-events:none;
  background:radial-gradient(circle,#fff 0 18%,transparent 20%),
    conic-gradient(from 0deg,transparent 0 40deg,#fff 45deg,transparent 50deg 130deg,#fff 135deg,transparent 140deg 220deg,#fff 225deg,transparent 230deg 310deg,#fff 315deg,transparent 320deg);
  border-radius:50%;animation:xwSpark 1.8s ease-in-out infinite;}
.xw-sp2{animation-delay:.9s}
@keyframes xwSpark{0%,100%{transform:scale(.2) rotate(0);opacity:0}45%{transform:scale(1.25) rotate(45deg);opacity:1}70%{opacity:.4}}
.xw-plinth{position:relative;width:100%;border-radius:10px 10px 4px 4px;display:flex;flex-direction:column;align-items:center;
  justify-content:center;color:#3a2408;box-shadow:inset 0 2px 0 rgba(255,255,255,.6),0 10px 26px rgba(0,0,0,.5);}
.xw-plinth::before{content:'';position:absolute;left:-4px;right:-4px;top:-8px;height:14px;border-radius:9px;
  background:linear-gradient(#fff,#e9f1fb);box-shadow:0 2px 0 rgba(0,0,0,.08);}
.xw-garland{position:absolute;left:-2px;right:-2px;top:8px;height:12px;border-radius:6px;
  background:repeating-linear-gradient(115deg,#1f6b3a 0 6px,#2c8a4c 6px 11px);box-shadow:0 2px 4px rgba(0,0,0,.25);}
.xw-garland::after{content:'';position:absolute;inset:2px 6px;
  background:radial-gradient(circle,#ffd34a 0 2px,transparent 2.6px) 0 0/16px 8px repeat-x,
    radial-gradient(circle,#ff4d4d 0 2px,transparent 2.6px) 8px 0/16px 8px repeat-x;animation:xwTwinkle 1.2s steps(1) infinite;}
@keyframes xwTwinkle{50%{filter:brightness(.55)}}
.xw-bow{position:absolute;top:1px;font-size:20px;filter:drop-shadow(0 1px 1px rgba(0,0,0,.3));}
.xw-rank{margin-top:18px;font-family:'Georgia',serif;font-size:clamp(20px,3.4vw,32px);font-weight:900;line-height:1;}
.xw-mlabel{font-size:10px;font-weight:800;letter-spacing:1.4px;text-transform:uppercase;opacity:.8;}
.xw-name{margin-top:8px;font-size:clamp(13px,1.9vw,18px);font-weight:800;color:#fff;text-shadow:0 2px 8px rgba(0,0,0,.8);line-height:1.25;}
.xw-dept{font-size:11px;font-weight:700;color:#bfe3ff;margin-top:2px;text-transform:uppercase;letter-spacing:.8px;}
.xw-stats{font-size:11.5px;color:#ffd24a;margin-top:3px;line-height:1.5;text-shadow:0 1px 5px rgba(0,0,0,.85);}
.xw-retry{margin:12px auto 0;cursor:pointer;border:1px solid rgba(255,255,255,.4);border-radius:999px;padding:7px 16px;
  background:rgba(255,255,255,.12);color:#fff;font-size:12px;}
.xw-foot{display:inline-block;margin-top:14px;padding:6px 16px;border-radius:999px;background:rgba(10,20,48,.6);
  font-size:13px;font-weight:700;color:#ffd24a;}
.xw-close{display:block;margin:12px auto 0;cursor:pointer;border:2px solid rgba(255,255,255,.6);border-radius:999px;
  padding:11px 32px;font-size:14px;font-weight:800;color:#fff;background:linear-gradient(135deg,#c81d25,#e8a33d);
  box-shadow:0 10px 24px rgba(0,0,0,.45);}
.xw-reopen{position:fixed;top:0;left:50%;transform:translateX(-50%);z-index:9991;cursor:pointer;display:flex;align-items:center;
  gap:8px;padding:9px 20px;border-radius:0 0 16px 16px;border:1px solid rgba(255,255,255,.45);border-top:none;color:#fff;
  background:linear-gradient(135deg,rgba(200,29,37,.85),rgba(31,79,140,.85));backdrop-filter:blur(8px);
  box-shadow:0 8px 22px rgba(0,0,0,.3);font-family:'Inter','Segoe UI',Tahoma,sans-serif;font-size:13px;}
.xw-reopen b{font-weight:800;} .xw-reopen small{opacity:.9;font-size:10.5px;}
@media(max-width:700px){
  .xw-inner{padding:62px 8px 18px}
  .xw-banner{padding:7px 14px;gap:6px}
  .xw-podiums{gap:2px}
  .xw-slot{width:32%}
  .xw-c1{height:clamp(150px,30vh,220px)} .xw-c2,.xw-c3{height:clamp(130px,26vh,190px)}
  .xw-stats{font-size:10px} .xw-foot{font-size:11px}
}
@media(prefers-reduced-motion:reduce){
  .xw-card *,.xw-card{animation:none!important}
  .xw-fx,.xw-burst{display:none}
}
`;
