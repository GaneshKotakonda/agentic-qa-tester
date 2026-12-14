import { Search } from 'lucide-react';

export function SearchField({ value, onChange, label, placeholder }) {
  return <label className="search-field">
    <Search size={17} aria-hidden="true" /><span className="sr-only">{label}</span>
    <input type="search" value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} />
  </label>;
}

export function SelectFilter({ value, onChange, label, options }) {
  return <label className="filter-select">
    <span className="sr-only">{label}</span>
    <select value={value} onChange={(event) => onChange(event.target.value)}>
      {Object.entries(options).map(([key, text]) => <option value={key} key={key}>{text}</option>)}
    </select>
  </label>;
}
