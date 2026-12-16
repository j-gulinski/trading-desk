import NumberField from '../trades/NumberField.jsx'

export default function ParamFields({ type, params, onChange }) {
  return (
    <div className="strategy-form__row">
      {Object.keys(params).map((name) => (
        <div key={`${type}-${name}`} className="panel-form__field">
          <label className="panel-form__label" htmlFor={`strategy-form-${name}`}>{name.toUpperCase()}</label>
          <NumberField
            id={`strategy-form-${name}`}
            value={params[name]}
            onChange={(next) => onChange({ ...params, [name]: next })}
          />
        </div>
      ))}
    </div>
  )
}
