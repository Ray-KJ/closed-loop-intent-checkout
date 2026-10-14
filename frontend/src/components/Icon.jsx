const paths = {
  arrow: 'M5 12h14m-6-6 6 6-6 6', chevron: 'm9 6 6 6-6 6',
  check: 'm5 12 4 4L19 6', close: 'm6 6 12 12M6 18 18 6',
  plus: 'M12 5v14M5 12h14', search: 'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0',
  key: 'M14 10a5 5 0 1 1-10 0 5 5 0 0 1 10 0m0 0h8m-3 0v4m-3-4v3',
  shield: 'M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3Zm-4 9 3 3 5-5',
  card: 'M3 8h18M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm2 12h4',
  box: 'm3 7 9 5 9-5M12 12v9M3 7l9-5 9 5v10l-9 5-9-5V7Zm4-2 9 5',
  spark: 'm12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z',
  clock: 'M12 8v5l3 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  settings: 'M4 7h16M4 17h16M8 4v6m8 4v6',
  lock: 'M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5V10Zm7 4v3',
}
export function Icon({ name, size = 20, ...props }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
    <path d={paths[name] || paths.spark} />
  </svg>
}
