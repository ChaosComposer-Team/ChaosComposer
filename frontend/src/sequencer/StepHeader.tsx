import { STEPS_PER_BAR } from './pattern'

/** Column headings for both grids. Longer patterns get a row of bar names above the steps. */
export default function StepHeader({ label, stepCount, activeStep }: { label: string; stepCount: number; activeStep: number | null }) {
  const bars = stepCount / STEPS_PER_BAR
  return <thead>
    {bars > 1 && <tr className="bar-row"><th aria-hidden="true" />{Array.from({ length: bars }, (_, bar) =>
      <th key={bar} scope="colgroup" colSpan={STEPS_PER_BAR} data-bar={bar + 1}><span>Bar {bar + 1}</span></th>)}</tr>}
    <tr><th scope="col">{label}</th>{Array.from({ length: stepCount }, (_, step) => <th scope="col" key={step}
      className={`${activeStep === step ? 'current-step' : ''} ${step && step % STEPS_PER_BAR === 0 ? 'bar-start' : ''}`}>{step % STEPS_PER_BAR + 1}</th>)}</tr>
  </thead>
}
