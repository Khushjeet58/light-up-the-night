const roleNames = { shelter: "Shelter", ngo: "NGO", volunteer: "Volunteer" };
const cognitoUrl = "https://esm.sh/aws-amplify@6.22.3";

export async function authenticateRole(config, localMode, publicDemoMode = false) {
  const demoMode = localMode || publicDemoMode;
  const gate = document.getElementById("auth-gate");
  const message = document.getElementById("auth-message");
  const error = document.getElementById("auth-error");
  const continueButton = document.getElementById("auth-continue");
  const signOutButton = document.getElementById("auth-signout");
  const localFields = document.getElementById("local-auth-fields");
  const localUsername = document.getElementById("local-username");
  const localPassword = document.getElementById("local-password");
  const choiceButtons = [...document.querySelectorAll("[data-auth-role]")];
  const configured = Boolean(config.userPoolId && config.userPoolClientId && config.domain);
  let selectedRole = demoMode ? "" : sessionStorage.getItem("requested-role") || "";
  if (demoMode) sessionStorage.removeItem("requested-role");
  let authLibrary = null;
  let signedInToken = null;

  function updateContinue() {
    const hasLocalCredentials = localUsername.value.trim() && localPassword.value;
    continueButton.disabled = !selectedRole || (demoMode
      ? !hasLocalCredentials
      : !configured || !authLibrary);
  }

  function choose(role) {
    selectedRole = role;
    if (!demoMode) sessionStorage.setItem("requested-role", role);
    for (const button of choiceButtons) {
      button.setAttribute("aria-pressed", String(button.dataset.authRole === role));
    }
    updateContinue();
    error.textContent = "";
  }

  for (const button of choiceButtons) {
    button.addEventListener("click", () => choose(button.dataset.authRole));
  }
  if (Object.hasOwn(roleNames, selectedRole)) choose(selectedRole);
  localFields.hidden = !demoMode;
  localUsername.addEventListener("input", updateContinue);
  localPassword.addEventListener("input", updateContinue);

  if (demoMode) {
    message.textContent = publicDemoMode && !localMode
      ? "Public demo mode · sample data only. Use the demo credentials listed below. No real account or personal data is involved."
      : "Local test only. Use the demo username and password listed in README; these are not real identities.";
    continueButton.textContent = "Enter demo workspace";
  } else if (!configured) {
    message.textContent = "Secure sign-in is not configured yet. Deploy the Cognito resources and add their outputs to the site configuration.";
  } else {
    message.textContent = "Sign-in is invite-only. A coordinator must approve your account and assign its role before you can enter.";
    continueButton.textContent = "Continue to secure sign-in";
    try {
      const [{ Amplify }, auth] = await Promise.all([
        import(cognitoUrl),
        import(`${cognitoUrl}/auth`),
      ]);
      authLibrary = auth;
      Amplify.configure({
        Auth: {
          Cognito: {
            userPoolId: config.userPoolId,
            userPoolClientId: config.userPoolClientId,
            loginWith: {
              oauth: {
                domain: config.domain,
                scopes: ["openid", "email"],
                redirectSignIn: [location.origin + location.pathname],
                redirectSignOut: [location.origin + location.pathname],
                responseType: "code",
              },
            },
          },
        },
      });
      const session = await auth.fetchAuthSession();
      signedInToken = session.tokens?.idToken || null;
    } catch {
      message.textContent = "The sign-in service is unavailable. Check the Cognito configuration and try again.";
    }
  }

  updateContinue();
  signOutButton.hidden = !signedInToken;

  return new Promise(resolve => {
    continueButton.addEventListener("click", async () => {
      error.textContent = "";
      continueButton.disabled = true;
      if (demoMode) {
        const { authenticateLocal } = await import("./dev-auth.js");
        const localIdentity = authenticateLocal(selectedRole, localUsername.value, localPassword.value);
        if (!localIdentity) {
          error.textContent = "These credentials do not belong to the selected workspace.";
          updateContinue();
          return;
        }
        sessionStorage.removeItem("requested-role");
        localPassword.value = "";
        gate.hidden = true;
        resolve({
          ...localIdentity,
          isDemo: true,
          getToken: async () => "",
          signOut: async () => {},
        });
        return;
      }

      if (!signedInToken) {
        sessionStorage.setItem("requested-role", selectedRole);
        message.textContent = "Redirecting to Cognito sign-in…";
        try {
          await authLibrary.signInWithRedirect();
        } catch {
          error.textContent = "Could not start sign-in. Try again.";
          continueButton.disabled = false;
        }
        return;
      }

      const claims = signedInToken.payload;
      let groups = claims["cognito:groups"] || [];
      if (typeof groups === "string") {
        try {
          const parsed = JSON.parse(groups);
          groups = Array.isArray(parsed) ? parsed : [parsed];
        } catch {
          groups = [groups];
        }
      }
      const approvedRoles = (Array.isArray(groups) ? groups : [groups])
        .filter(group => Object.values(roleNames).includes(group));
      if (approvedRoles.length !== 1) {
        error.textContent = "This account has no single approved workspace. Ask the coordinator to assign exactly one role group.";
        continueButton.disabled = false;
        signOutButton.hidden = false;
        return;
      }
      if (approvedRoles[0] !== roleNames[selectedRole]) {
        error.textContent = `This account is approved for ${approvedRoles[0]}, not ${roleNames[selectedRole]}. Choose the approved workspace.`;
        continueButton.disabled = false;
        return;
      }

      const volunteerId = claims["custom:volunteer_id"] || "";
      if (approvedRoles[0] === "Volunteer" && !volunteerId) {
        error.textContent = "The coordinator has not linked this account to a volunteer profile yet.";
        continueButton.disabled = false;
        return;
      }

      sessionStorage.removeItem("requested-role");
      gate.hidden = true;
      resolve({
        role: approvedRoles[0],
        sub: claims.sub,
        volunteerId,
        displayName: claims.preferred_username || claims.name || "Verified account",
        getToken: async () => (await authLibrary.fetchAuthSession()).tokens?.idToken?.toString() || "",
        signOut: authLibrary.signOut,
      });
    });

    signOutButton.addEventListener("click", async () => {
      try {
        await authLibrary?.signOut();
      } finally {
        sessionStorage.removeItem("requested-role");
        location.reload();
      }
    });
  });
}