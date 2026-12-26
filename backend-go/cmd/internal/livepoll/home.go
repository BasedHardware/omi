package livepoll

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func bindHome(s *convwritestore.Store, codec crypt.Codec, cfg conversationviews.ListConfig) {
	env := readmodel.HomeConfig{}
	if cfg.Env != nil {
		for _, key := range homeproject.ConfigKeys() {
			if val, ok := cfg.Env(key); ok {
				env[key] = val
			}
		}
	}
	s.Codec = codec
	s.ReadyMembers = homeproject.StepEnabled(env)
	s.HomeStep = func(row map[string]any) (any, bool, error) {
		now := s.Clock.Now()
		card, err := homeproject.ListRow(row, readmodel.ListRowInputs{Config: env, Now: now})
		if err != nil {
			return nil, false, err
		}
		visible, err := rowvisible.Visible(row, readmodel.Visibility{Presentation: true, Now: now})
		return card["home_step"], visible, err
	}
}
