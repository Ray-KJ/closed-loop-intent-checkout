export function decodeBase64url(value) {
  const base64 = value.replaceAll('-', '+').replaceAll('_', '/')
  return Uint8Array.from(atob(base64.padEnd(Math.ceil(base64.length / 4) * 4, '=')), (char) => char.charCodeAt(0)).buffer
}
export function encodeBase64url(value) {
  return btoa(String.fromCharCode(...new Uint8Array(value))).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}
function requireWebAuthn() {
  if (!globalThis.isSecureContext || !globalThis.navigator?.credentials || !globalThis.PublicKeyCredential) throw new Error('Passkeys require a supported browser and a secure origin. Use http://localhost:5173 for development.')
}
function decodeDescriptors(values) {
  return values?.map((value) => ({ ...value, id: decodeBase64url(value.id) }))
}
export async function enrollPasskey(options) {
  requireWebAuthn()
  const publicKey = { ...options, challenge: decodeBase64url(options.challenge), user: { ...options.user, id: decodeBase64url(options.user.id) }, excludeCredentials: decodeDescriptors(options.excludeCredentials) }
  const credential = await navigator.credentials.create({ publicKey })
  if (!credential) throw new Error('Passkey creation was cancelled.')
  return { id: credential.id, rawId: encodeBase64url(credential.rawId), type: credential.type, response: {
    clientDataJSON: encodeBase64url(credential.response.clientDataJSON), attestationObject: encodeBase64url(credential.response.attestationObject), transports: credential.response.getTransports?.() || [],
  } }
}
export async function signWithPasskey(options) {
  requireWebAuthn()
  const publicKey = { ...options, challenge: decodeBase64url(options.challenge), allowCredentials: decodeDescriptors(options.allowCredentials) }
  const credential = await navigator.credentials.get({ publicKey })
  if (!credential) throw new Error('Passkey signing was cancelled.')
  return { credential_id: credential.id, authenticator_data: encodeBase64url(credential.response.authenticatorData), client_data_json: encodeBase64url(credential.response.clientDataJSON), signature: encodeBase64url(credential.response.signature) }
}
