const localAccounts = {
  shelter: {
    username: "shelter.test",
    password: "ShelterTest!2026",
    role: "Shelter",
    sub: "local-shelter-test",
  },
  ngo: {
    username: "ngo.test",
    password: "NgoTest!2026",
    role: "NGO",
    sub: "local-ngo-test",
  },
  volunteer: {
    username: "volunteer.test",
    password: "VolunteerTest!2026",
    role: "Volunteer",
    sub: "local-volunteer-test",
    volunteerId: "v1",
  },
};

export function authenticateLocal(role, username, password) {
  const account = localAccounts[role];
  if (!account || account.username !== username.trim().toLowerCase()
      || account.password !== password) {
    return null;
  }
  return {
    role: account.role,
    sub: account.sub,
    volunteerId: account.volunteerId || "",
    displayName: account.username,
  };
}