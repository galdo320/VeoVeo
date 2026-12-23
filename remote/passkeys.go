package main

// Passkey operations are single requests over private pipes. No HTTP server,
// local account database, certificate key or tailnet state is opened here.
import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"

	"github.com/go-webauthn/webauthn/protocol"
	wa "github.com/go-webauthn/webauthn/webauthn"
)

var nodeDNS = regexp.MustCompile("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?[.][a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?[.]ts[.]net$")
var denied = errors.New("passkey verification failed")

type operation struct {
	Op       string
	Host     string
	User     string
	Handle   []byte
	Keys     []wa.Credential
	Session  wa.SessionData
	Response json.RawMessage
}

func (a *operation) WebAuthnID() []byte                   { return a.Handle }
func (a *operation) WebAuthnName() string                 { return a.User }
func (a *operation) WebAuthnDisplayName() string          { return a.User }
func (a *operation) WebAuthnCredentials() []wa.Credential { return a.Keys }
func (a *operation) identify(id, handle []byte) (wa.User, error) {
	if bytes.Equal(handle, a.Handle) {
		for i := range a.Keys {
			if bytes.Equal(a.Keys[i].ID, id) {
				return a, nil
			}
		}
	}
	return nil, denied
}

func verifyPasskey(in io.Reader, out io.Writer) error {
	var a operation
	if json.NewDecoder(io.LimitReader(in, 256<<10)).Decode(&a) != nil ||
		!nodeDNS.MatchString(a.Host) || len(a.Handle) != 32 || len(a.Keys) > 10 || a.User == "" {
		return denied
	}
	origin := "https://" + a.Host
	rp, err := wa.New(&wa.Config{
		RPID: a.Host, RPDisplayName: "VeoVeo", RPOrigins: []string{origin},
		AuthenticatorSelection: protocol.AuthenticatorSelection{UserVerification: protocol.VerificationRequired},
		AttestationPreference:  protocol.PreferNoAttestation,
	})
	if err != nil {
		return denied
	}
	encode := json.NewEncoder(out)
	switch a.Op {
	case "register":
		var exclude []protocol.CredentialDescriptor
		for i := range a.Keys {
			exclude = append(exclude, a.Keys[i].Descriptor())
		}
		options, session, err := rp.BeginRegistration(&a, wa.WithResidentKeyRequirement(protocol.ResidentKeyRequirementRequired), wa.WithExclusions(exclude))
		if err != nil {
			return denied
		}
		return encode.Encode(map[string]any{"options": options, "session": session})
	case "login":
		options, session, err := rp.BeginDiscoverableLogin(wa.WithUserVerification(protocol.VerificationRequired))
		if err != nil {
			return denied
		}
		return encode.Encode(map[string]any{"options": options, "session": session})
	}
	if a.Session.UserVerification != protocol.VerificationRequired || a.Session.RelyingPartyID != a.Host ||
		(a.Session.Origin != "" && a.Session.Origin != origin) || a.Session.Challenge == "" {
		return denied
	}
	req, err := http.NewRequest("POST", origin+"/", bytes.NewReader(a.Response))
	if err != nil {
		return denied
	}
	req.Header.Set("Content-Type", "application/json")
	var cred *wa.Credential
	switch a.Op {
	case "register-finish":
		cred, err = rp.FinishRegistration(&a, a.Session, req)
	case "login-finish":
		_, cred, err = rp.FinishPasskeyLogin(a.identify, a.Session, req)
	default:
		return denied
	}
	if err != nil || cred == nil || !cred.Flags.UserVerified || !cred.Flags.UserPresent ||
		cred.Authenticator.CloneWarning || len(cred.ID) == 0 || len(cred.ID) > 1023 {
		return denied
	}
	// Discard attestation material. Only the public credential needs persistence.
	cred.Attestation = wa.CredentialAttestation{}
	return encode.Encode(cred)
}
