# ===============================
# S.A.R.A.H SPECIFIC AGENT
# ===============================

from .baseAgent import BaseCharacter


class SarahAgent(BaseCharacter):
    def __init__(self):
        super().__init__("S.A.R.A.H", character_id="sarah")
    
    def create_state_machine(self):
        from mainAgent import SarahStateMachine
        return SarahStateMachine(self)
        
    def SetupPersonality(self):
        from modules.soul import bearing

        soul = bearing.load_soul("sarah")
        for trait, value in soul["mbti"].items():
            setattr(self.personalityModule, trait, value)
        self.soul.mental_state.enneagram.from_dict(soul["enneagram"])

        self.personalityModule.DeterminePersonalityType()
        self.personalityModule.CalculateDecisionWeights()

        # Mirror the trait values into the Soul's MentalState so the
        # needs/drives simulation (chaos-mind curiosity/explore drive, etc.)
        # is actually driven by the same personality, not a separate default.
        mbti = self.soul.mental_state.mbti
        mbti.energy = self.personalityModule.energy
        mbti.mind = self.personalityModule.mind
        mbti.nature = self.personalityModule.nature
        mbti.tactics = self.personalityModule.tactics
        mbti.identity = self.personalityModule.identity
        mbti.confidence = self.personalityModule.decisionConfidence
        mbti.risk_tolerance = self.personalityModule.riskTolerance
