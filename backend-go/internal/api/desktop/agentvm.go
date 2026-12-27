package desktop

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

func retiredVM() apix.Output {
	return apix.Output{
		Status: 410,
		Reason: reasonVMRetired,
		Body:   map[string]string{"detail": "The cloud Agent VM has been retired and can no longer be provisioned."},
	}
}

func vmStatus() apix.Output {
	return apix.Output{Raw: []byte("null"), Header: map[string]string{"Content-Type": "application/json"}}
}
