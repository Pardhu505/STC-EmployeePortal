// Santa's Gift — Christmas 2026 on the STC portal.
// A 3D cartoon Santa waddles along the bottom of the screen, with a hanging banner at the top:
// "Tap on Santa to earn a Christmas gift". Tapping him makes him pull a gift out of his sack and
// throw it to the middle of the screen; tapping the gift opens a greeting card with a friendly roast.
//
// The scene itself (three.js, ~145 KB gzipped) lives in public/santa/santa-gift.js and is only
// downloaded a few seconds after the dashboard has loaded, during the season. Source code for that
// file: santa-source/ in the delivery zip (build with `node build.mjs`).
import { useEffect } from 'react';
import { useAuth } from '../contexts/AuthContext';

const SEASON_START = new Date('2026-12-18T00:00:00+05:30');
const SEASON_END = new Date('2027-01-06T00:00:00+05:30');
const SANTA_URL = `${process.env.PUBLIC_URL || ''}/santa/santa-gift.js?v=4`;

const SantaGift = () => {
  const { user } = useAuth();
  const name = (user && (user.name || user.email)) || '';
  const email = (user && user.email) || '';
  const department = (user && user.department) || '';
  const team = (user && user.team) || '';
  const designation = (user && (user.designation || user.role)) || '';
  const gender = (user && user.gender) || '';

  useEffect(() => {
    const now = new Date();
    if (!name || now < SEASON_START || now >= SEASON_END) return undefined;
    let santa = null;
    let cancelled = false;
    const timer = setTimeout(() => {
      import(/* webpackIgnore: true */ SANTA_URL)
        .then((m) => {
          if (!cancelled) santa = m.mount({ user: { name, email, department, team, designation, gender } });
        })
        .catch((e) => console.warn('Santa could not load:', e));
    }, 2500);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      if (santa) santa.destroy();
    };
  }, [name, email, department, team, designation, gender]);

  return null;
};

export default SantaGift;
