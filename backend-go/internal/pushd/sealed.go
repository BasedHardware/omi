package pushd

import "errors"

// ErrSealNotPorted is the stub Seal's refusal. Seal (F4, SCA-8610 lane L1) replaces it with
// the check of a window's frames against its PCM.
var ErrSealNotPorted = errors.New("pushd: custody window seal is not ported")

// SealedWindow is a Window whose frame checkpoints were derived from and checked against its
// PCM: pusher.py checks payload against frames only on the framed path (audio_outbox.py
// 255-264), and pushd checks every window. It is the only window the custody writer
// commits. Its field is unexported, so Seal is the only constructor; the zero value holds no
// PCM, which Window.Validate refuses.
type SealedWindow struct{ w Window }

// Seal checks w and returns it sealed. This build has no seal: it refuses every window, so
// nothing can be committed through a SealedWindow until lane L1 lands.
func Seal(Window) (SealedWindow, error) { return SealedWindow{}, ErrSealNotPorted }

// Window is the sealed window.
func (s SealedWindow) Window() Window { return s.w }
