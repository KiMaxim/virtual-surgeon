// The virtual-surgeon site: the hospital folder you bring home, explained. The page is a stack of printed
// forms on a desk: the white sheet says what the assistant does and never does (the photocopied heart lies
// behind it), and the yellow, pink and blue copies show it at work on an example paper, example readings and
// an example urgent reply; a short technical strip closes it. React Bits: CardNav (the menu), DitherVeil (the
// heart), BlurText (the title arriving), Magnet (the stamp leaning to the pointer), ScrollVelocity (the
// printed band between sheets), DecryptedText (the paper being read) and CountUp (figures counting in).
import BlurText from './reactbits/BlurText/BlurText.jsx';
import CardNav from './reactbits/CardNav/CardNav.jsx';
import CountUp from './reactbits/CountUp/CountUp.jsx';
import DecryptedText from './reactbits/DecryptedText/DecryptedText.jsx';
import DitherVeil from './reactbits/DitherVeil/DitherVeil.jsx';
import Magnet from './reactbits/Magnet/Magnet.jsx';
import { ScrollVelocity } from './reactbits/ScrollVelocity/ScrollVelocity.jsx';
import { useNarrow, useNearViewport, useReducedMotion } from './site/hooks.js';
import { useAnchorScroll } from './site/scroll.js';
import { Box, Dial, HeartMark } from './site/art.jsx';

const INTRO = '/app#/intro';
const DASHBOARD = '/app#/home';
const TODAY = new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });

const NAV = [
  { label: 'On this form', description: 'What it does, shown on an example.',
    links: [{ label: 'Your papers, explained', href: '#papers' }, { label: 'How you are doing', href: '#progress' },
      { label: 'When to call', href: '#safety' }, { label: 'Technical sheet', href: '#appendix' }] },
  { label: 'Your recovery', description: 'The app, on this Mac.',
    links: [{ label: 'Dashboard', href: DASHBOARD }, { label: 'Consultation', href: '/app#/chat' },
      { label: 'Progress check', href: '/app#/measure' }, { label: 'Records', href: '/app#/records' }] },
  { label: 'Meet it', description: 'It introduces itself in under a minute.',
    links: [{ label: 'Watch the intro', href: INTRO }] },
];

// CardNav's own palette, moved onto the form: paper, green rules, square corners.
const NAV_THEME = {
  '--cn-radius': '6px', '--cn-panel': '#fbfbf7', '--cn-solid': '#fbfbf7', '--cn-tile': '#ffffff',
  '--cn-tile-rim': '#6fa58a', '--cn-edge': '#6fa58a', '--cn-text': '#1c2433', '--cn-muted': '#4a5466',
  '--cn-hover': 'rgba(31, 122, 77, 0.07)', '--cn-ring': '#1c2433', '--cn-shadow': 'none', '--cn-highlight': 'transparent',
};

const BRAND = (
  <span className="nav-brand"><HeartMark />virtual-surgeon</span>
);

const DOES = ['Explains your reports', 'Measures your joint', 'Talks through worries', 'Flags when to call'];
const NEVER = ['Diagnoses or reads X-rays', 'Changes medicines', 'Invents exercises', 'Replaces your surgeon'];

function Sheet({ reduced }) {
  const [ref, near] = useNearViewport('600px');
  const narrow = useNarrow();
  return (
    <section className="sheet first" id="top" ref={ref} aria-labelledby="title">
      <CardNav logo={BRAND} logoAlt="virtual-surgeon, back to the top" logoHref="#top" items={NAV} theme="light"
        surface="solid" maxWidth={1120} cardHeight={176} accentColor="#5b3fa0" ariaLabel="Site" style={NAV_THEME}
        className="form-nav" />

      <div className="form-head">
        <div><p className="label">Form</p><p className="value">Recovery at home</p></div>
        <div><p className="label">For</p><p className="value">Anyone after orthopedic surgery</p></div>
        <div><p className="label">Kept on</p><p className="value">Your Mac only</p></div>
        <div><p className="label">Date</p><p className="value">{TODAY}</p></div>
      </div>

      <div className="hero-heart" aria-hidden="true">
        {near && (
          <DitherVeil src="/static/heart.svg" fit="contain" pattern="floyd" pixelSize={2} palette="duotone"
            inkColor="#ffffff" paperColor="#1c2433" brightness={-0.18} contrast={1.3}
            revealRadius={narrow ? 110 : 190} softness={0.6} linger={1} clickBurst />
        )}
      </div>

      <div className="first-body">
        <h1 id="title">
          {reduced ? 'Your surgery papers, explained in plain words.' : (
            <BlurText text="Your surgery papers, explained in plain words." trigger="load" animateBy="words"
              direction="top" delay={90} stepDuration={0.4} className="blur-title" />
          )}
        </h1>
        <p className="lede">A private AI assistant for your recovery. It runs on your Mac.</p>
        <div className="act">
          <Magnet padding={60} magnetStrength={4} disabled={reduced} wrapperClassName="stamp-magnet">
            <a className="stamp" href={INTRO}>Meet your virtual-surgeon</a>
          </Magnet>
          <a className="plain-link" href={DASHBOARD}>Go to my dashboard</a>
        </div>
        <div className="ticks">
          <fieldset>
            <legend className="label">It</legend>
            <ul>{DOES.map(t => <li key={t}><Box ticked />{t}</li>)}</ul>
          </fieldset>
          <fieldset>
            <legend className="label">It never</legend>
            <ul>{NEVER.map(t => <li key={t}><Box crossed />{t}</li>)}</ul>
          </fieldset>
        </div>
      </div>
    </section>
  );
}

const BAND = 'Plain words  ·  Your Mac only  ·  Warning signs first  ·  Your surgeon decides  ·  ';

function Band({ reduced }) {
  if (reduced) return <p className="band band-still" aria-hidden="true">{BAND}</p>;
  return (
    <div className="band" aria-hidden="true">
      <ScrollVelocity texts={[BAND]} velocity={28} numCopies={4} damping={60} stiffness={300}
        parallaxClassName="band-track" scrollerClassName="band-line" />
    </div>
  );
}

function Papers({ reduced }) {
  return (
    <section className="sheet canary" id="papers" aria-labelledby="papers-title">
      <header className="sheet-head">
        <h2 id="papers-title">Your papers, explained</h2>
        <p>Photograph it. Check the text. Read it in plain words.</p>
      </header>
      <div className="two-up">
        <div className="paper">
          <p className="label">The paper <span className="example">example, not a real patient</span></p>
          <div className="typed" aria-label="Example discharge summary">
            <p className="typed-title">Discharge summary</p>
            <p><b>Diagnosis:</b>{' '}
              <DecryptedText text="Closed fracture of the shafts of the left radius and ulna." animateOn={reduced ? 'none' : 'view'}
                sequential speed={18} revealDirection="start" useOriginalCharsOnly parentClassName="decrypt" />
            </p>
            <p><b>Procedure:</b>{' '}
              <DecryptedText text="Open reduction and internal fixation, 3.5 mm LCP plates on radius and ulna." animateOn={reduced ? 'none' : 'view'}
                sequential speed={14} revealDirection="start" useOriginalCharsOnly parentClassName="decrypt" />
            </p>
            <p><b>Instructions:</b> No lifting more than 1 kg with the left arm for 6 weeks. No forced stretching.</p>
            <p><b>Return immediately if:</b> fever, increasing pain or swelling, wound discharge, numb or cold fingers.</p>
          </div>
        </div>
        <div className="plain">
          <p className="label">In plain words</p>
          <dl className="filled">
            <dt>What happened</dt>
            <dd>Both bones of your left forearm broke in the middle. The skin was not broken.</dd>
            <dt>What to avoid</dt>
            <dd>Lifting more than 1 kg with that arm (about a full bottle of water) for 6 weeks.</dd>
            <dt>Go back straight away if</dt>
            <dd>You get a fever, more pain or swelling, fluid from the wound, or numb or cold fingers.</dd>
          </dl>
          <p className="label">Ask your surgeon</p>
          <ol className="questions">
            <li>When can I lift more than 1 kg?</li>
          </ol>
        </div>
      </div>
      <div className="legend" aria-label="How sure each fact is">
        <span><i className="ink solid" />From your document</span>
        <span><i className="ink dashed" />A camera estimate, or something you said</span>
        <span><i className="ink empty" />Not known yet</span>
      </div>
    </section>
  );
}

const READINGS = [
  ['2 Dec', 34], ['9 Dec', 27], ['16 Dec', 21], ['23 Dec', 15],
];

function Progress() {
  const last = READINGS[READINGS.length - 1][1];
  return (
    <section className="sheet pink" id="progress" aria-labelledby="progress-title">
      <header className="sheet-head">
        <h2 id="progress-title">How you are doing</h2>
        <p>The camera measures how straight your elbow gets, and counts your exercise reps.</p>
      </header>
      <div className="two-up">
        <figure className="dial-box">
          <Dial deficit={last} />
          <figcaption>
            <span className="estimate"><CountUp from={last} to={READINGS[0][1]} direction="down" duration={1.6} />°</span>
            {' '}short of straight. Lower is better.
          </figcaption>
        </figure>
        <table className="readings">
          <caption className="label">Readings <span className="example">example, not a real patient</span></caption>
          <thead><tr><th scope="col">Date</th><th scope="col">Short of straight</th><th scope="col">Physiotherapist</th></tr></thead>
          <tbody>
            {READINGS.map(([d, v]) => (
              <tr key={d}><td>{d}</td><td><span className="estimate">{v}°</span></td><td><i className="ink empty" aria-label="Not known yet" /></td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Safety() {
  return (
    <section className="sheet blue" id="safety" aria-labelledby="safety-title">
      <header className="sheet-head">
        <h2 id="safety-title">When to stop and call</h2>
        <p>Warning signs are checked in code, before the AI answers.</p>
      </header>
      <div className="two-up">
        <div className="exchange">
          <p className="label">You wrote <span className="example">example</span></p>
          <p className="said">My fingers feel numb and cold tonight.</p>
          <div className="urgent-copy" role="note">
            <p className="urgent-stamp">Urgent</p>
            <p>
              What you described can be a sign of a complication that needs to be checked today, not at your next
              routine visit. Please contact your surgeon or the hospital now. If it is getting worse quickly, or
              your fingers are cold, pale or blue, go to the emergency department or call your local emergency number.
            </p>
          </div>
        </div>
        <ol className="clauses">
          <li><span><b>Warning signs first.</b> On every message.</span></li>
          <li><span><b>Your surgeon decides.</b> Their word wins.</span></li>
          <li><span><b>Unknown stays unknown.</b> Never guessed.</span></li>
        </ol>
      </div>
    </section>
  );
}

const SPEC = [
  ['Model', 'MedGemma 2 E4B, on the Mac’s GPU through LiteRT-LM; one job at a time'],
  ['Data', 'SQLite and local files on this Mac; nothing is sent anywhere'],
  ['Safety', 'Deterministic warning-sign rules run before every reply; crisis language is never cancelled by a "no"'],
  ['Evals', 'About 35 cases over every model role; model cases run 3 times, safety cases must pass every time; regressions gated against a baseline'],
  ['Measurement', 'MediaPipe pose landmarks, elbow angle smoothed and held steady before a reading counts'],
  ['Documents', 'macOS text recognition in English and Russian; X-rays are stored and never read by the model'],
  ['Code', 'Python domain, application and infrastructure layers enforced by import contracts; React site built with Vite'],
];

// CountUp's "down" counts from `to` to `from`.
const FIGURES = [
  { to: 100, from: 0, down: true, suffix: ' bytes', label: 'leave your Mac' },
  { to: 35, label: 'evaluation cases' },
  { to: 3, label: 'runs of each AI case' },
  { to: 100, suffix: '%', label: 'safety cases must pass' },
];

function Appendix() {
  return (
    <section className="sheet appendix" id="appendix" aria-labelledby="appendix-title">
      <header className="sheet-head">
        <h2 id="appendix-title">Under the hood</h2>
        <p>For reviewers.</p>
      </header>
      <dl className="figures">
        {FIGURES.map(f => (
          <div key={f.label}>
            <dt><CountUp from={f.from ?? 0} to={f.to} direction={f.down ? 'down' : 'up'} duration={1.4} suffix={f.suffix ?? ''} /></dt>
            <dd>{f.label}</dd>
          </div>
        ))}
      </dl>
      <details className="spec-fold">
        <summary>The full technical sheet</summary>
        <table className="spec">
          <tbody>{SPEC.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{v}</td></tr>)}</tbody>
        </table>
      </details>
    </section>
  );
}

function Close() {
  return (
    <section className="sheet close" aria-label="Start">
      <div>
        <p className="label">Ready when you are</p>
        <p className="close-line">It introduces itself in under a minute.</p>
      </div>
      <div className="act">
        <a className="stamp" href={INTRO}>Meet your virtual-surgeon</a>
        <a className="plain-link" href={DASHBOARD}>Go to my dashboard</a>
      </div>
      <p className="fine">Prototype, not a medical device. Medical content beyond the original forearm rules is not clinically reviewed.</p>
    </section>
  );
}

export default function App() {
  const reduced = useReducedMotion();
  useAnchorScroll(reduced);
  return (
    <main className="folder">
      <Sheet reduced={reduced} />
      <Band reduced={reduced} />
      <Papers reduced={reduced} />
      <Progress />
      <Safety />
      <Appendix />
      <Close />
    </main>
  );
}
