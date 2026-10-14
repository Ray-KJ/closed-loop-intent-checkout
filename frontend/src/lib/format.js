import { expiryInputValue } from './authorization'

export const money = (cents) => `SGD ${(cents / 100).toFixed(2)}`
export const expiryDate = (value) => new Intl.DateTimeFormat('en-SG', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Singapore',
}).format(new Date(`${expiryInputValue(value)}T12:00:00+08:00`))
export const dateTime = (value) => new Intl.DateTimeFormat('en-SG', {
  day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Singapore',
}).format(new Date(value))
export const date = (value) => new Intl.DateTimeFormat('en-SG', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Singapore',
}).format(new Date(value))
