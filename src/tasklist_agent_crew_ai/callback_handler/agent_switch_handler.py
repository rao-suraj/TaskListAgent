class AgentSwitchHandler:
    def __init__(self, crew_service_instance=None):
        self.crew_service_instance = crew_service_instance

    def task_callback(self, step_output):
        agent_name = step_output.agent.strip().lower()
        if agent_name == "business analyst":
            msg = "SWITCH: Expereinced Developer"
        elif agent_name == "expereinced developer":
            msg = "SWITCH: Project Manager"
        else:
            msg = "SWITCH: TASK COMPLETED"
        self.crew_service_instance.send_outbound({"type": "message", "message": msg})
