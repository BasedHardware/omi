package actionitems

// VectorChange describes a derived index update from the effects worker.
type VectorChange struct {
	ID          string
	Description string
	Delete      bool
}
