let stripeScript
export async function loadTestStripe() {
  const key = import.meta.env.VITE_STRIPE_PUBLISHABLE_KEY
  if (!key?.startsWith('pk_test_')) throw new Error('Configure a Stripe test publishable key before adding funds.')
  if (!globalThis.Stripe) {
    stripeScript ||= new Promise((resolve, reject) => {
      const script = document.createElement('script')
      script.src = 'https://js.stripe.com/v3/'
      script.onload = resolve
      script.onerror = () => { script.remove(); stripeScript = null; reject(new Error('Stripe could not load. Please try again.')) }
      document.head.append(script)
    })
    await stripeScript
  }
  return globalThis.Stripe(key)
}
