// Drawn for this site in the form's own technique: printed boxes, ballpoint ticks, a protractor dial.

export function HeartMark() {
  return (
    <svg className="heart-mark" viewBox="0 0 32 32" aria-hidden="true">
      <path d="M16 28C8.6 22.6 3 17.8 3.6 11.2 4.2 5.6 10.8 3.4 16 9c5.2-5.6 11.8-3.4 12.4 2.2C29 17.8 23.4 22.6 16 28z" />
    </svg>
  );
}

// A printed checkbox, ticked or crossed out in ballpoint.
export function Box({ ticked = false, crossed = false }) {
  return (
    <svg className="box" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="2.5" y="2.5" width="19" height="19" rx="1.5" className="box-frame" />
      {ticked && <path className="box-pen" d="M6.5 12.5 10.5 16.5 18 7.5" />}
      {crossed && <path className="box-pen" d="M7 7l10 10M17 7 7 17" />}
    </svg>
  );
}

// The elbow seen from the side over a protractor: the forearm stops `deficit` degrees short of straight.
export function Dial({ deficit }) {
  const cx = 150, cy = 150, r = 120;
  const rad = (deficit * Math.PI) / 180;
  const fx = cx + Math.cos(rad) * 112, fy = cy - Math.sin(rad) * 112;
  const ticks = Array.from({ length: 19 }, (_, i) => i * 10);
  return (
    <svg className="dial" viewBox="0 0 300 172" role="img" aria-label={`Elbow ${deficit} degrees short of straight`}>
      <path className="dial-arc" d={`M${cx - r} ${cy}a${r} ${r} 0 0 1 ${2 * r} 0`} />
      {ticks.map(t => {
        const a = (t * Math.PI) / 180, long = t % 30 === 0;
        const x1 = cx + Math.cos(a) * r, y1 = cy - Math.sin(a) * r;
        const x2 = cx + Math.cos(a) * (r - (long ? 12 : 6)), y2 = cy - Math.sin(a) * (r - (long ? 12 : 6));
        return <line key={t} className="dial-tick" x1={x1} y1={y1} x2={x2} y2={y2} />;
      })}
      <path className="dial-gap" d={`M${cx + 100} ${cy}A100 100 0 0 0 ${cx + Math.cos(rad) * 100} ${cy - Math.sin(rad) * 100}`} />
      <line className="dial-straight" x1={cx} y1={cy} x2={cx + 112} y2={cy} />
      <line className="dial-upper" x1={cx - 112} y1={cy} x2={cx} y2={cy} />
      <line className="dial-fore" x1={cx} y1={cy} x2={fx} y2={fy} />
      <circle className="dial-joint" cx={cx} cy={cy} r="7" />
    </svg>
  );
}
