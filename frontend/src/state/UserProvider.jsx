import { useState } from 'react'
import { getUser } from '../api'
import { useResource } from '../hooks/useResource'
import { UserContext } from './user-context'

export function UserProvider({ children }) {
  const resource = useResource(getUser)
  const [updatedUser, setUpdatedUser] = useState(undefined)
  const user = updatedUser === undefined ? resource.data : updatedUser
  return <UserContext.Provider value={{ user, setUser: setUpdatedUser,
    loading: resource.loading, error: resource.error, reload: resource.reload }}>
    {children}
  </UserContext.Provider>
}
