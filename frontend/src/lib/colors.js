// Legacy signed records retain their original string payload; normalize only new edits.
export function colorSet(value) {
  if (value == null) return null
  return [...new Set(Array.isArray(value) ? value : [value])].sort((a, b) => {
    const left = Array.from(a, (char) => char.codePointAt(0))
    const right = Array.from(b, (char) => char.codePointAt(0))
    for (let i = 0; i < Math.min(left.length, right.length); i++) if (left[i] !== right[i]) return left[i] - right[i]
    return left.length - right.length
  })
}
export const colorLabel = (value) => colorSet(value)?.join(' or ') || 'Any color'
