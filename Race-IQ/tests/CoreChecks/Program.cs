using System;
using RaceIQ.Core;

internal static class Program
{
    private const float Dt = 1f / 60f;
    private static int checks;

    private static void Main()
    {
        TestJumpAndCoyote();
        TestJumpBuffer();
        TestJumpCutAndSlide();
        TestRaceLifecycle();
        TestOscillation();
        Console.WriteLine("Passed " + checks + " core checks.");
    }

    private static void TestJumpAndCoyote()
    {
        var m = new Movement(new MovementSettings());
        m.Step(new MovementInput(), true, true, Dt);
        for (int i = 0; i < 6; i++) m.Step(new MovementInput(), false, true, Dt);
        m.Step(new MovementInput { JumpPressed = true, JumpHeld = true }, false, true, Dt);
        Check(m.JumpedThisStep && m.VerticalSpeed > 0, "jump within coyote window");

        m.Reset();
        m.Step(new MovementInput(), true, true, Dt);
        for (int i = 0; i < 9; i++) m.Step(new MovementInput(), false, true, Dt);
        m.Step(new MovementInput { JumpPressed = true, JumpHeld = true }, false, true, Dt);
        Check(!m.JumpedThisStep, "expired coyote time");
    }

    private static void TestJumpBuffer()
    {
        var m = new Movement(new MovementSettings());
        m.Step(new MovementInput { JumpPressed = true, JumpHeld = true }, false, true, Dt);
        for (int i = 0; i < 5; i++) m.Step(new MovementInput { JumpHeld = true }, false, true, Dt);
        m.Step(new MovementInput { JumpHeld = true }, true, true, Dt);
        Check(m.JumpedThisStep, "buffered jump on landing");
        m.Step(new MovementInput { JumpHeld = true }, false, true, Dt);
        Check(!m.JumpedThisStep, "buffer consumed once");

        m.Reset();
        m.Step(new MovementInput { JumpPressed = true, JumpHeld = true }, false, true, Dt);
        for (int i = 0; i < 10; i++) m.Step(new MovementInput { JumpHeld = true }, false, true, Dt);
        m.Step(new MovementInput { JumpHeld = true }, true, true, Dt);
        Check(!m.JumpedThisStep, "expired jump buffer");

        m.Reset();
        m.Step(new MovementInput { Direction = 1f }, true, true, Dt);
        Check(m.HorizontalSpeed > 0f && m.HorizontalSpeed < 7f, "running accelerates");
        for (int i = 0; i < 60; i++) m.Step(new MovementInput { Direction = 1f }, true, true, Dt);
        Check(Math.Abs(m.HorizontalSpeed - 7f) < 0.001f, "running speed is capped");
    }

    private static void TestJumpCutAndSlide()
    {
        var m = new Movement(new MovementSettings());
        m.Step(new MovementInput { JumpPressed = true, JumpHeld = true }, true, true, Dt);
        float heldSpeed = m.VerticalSpeed;
        m.Step(new MovementInput(), false, true, Dt);
        Check(m.VerticalSpeed < heldSpeed * 0.6f, "release cuts upward speed");
        m.Reset();
        m.Step(new MovementInput { SlideHeld = true }, true, true, Dt);
        m.Step(new MovementInput(), true, false, Dt);
        Check(m.Sliding, "cannot stand beneath ceiling");
        m.Hit(2f, 4f);
        m.Step(new MovementInput(), false, false, Dt);
        Check(m.Sliding, "impact does not force standing beneath ceiling");
        m.Step(new MovementInput(), true, true, Dt);
        Check(!m.Sliding, "stand when clear");
        m.Hit(3f, 4f);
        Check(m.HorizontalSpeed == 3f && m.VerticalSpeed == 4f, "impact applies bounded caller impulse");
        m.AddHorizontalVelocity(1.5f);
        Check(m.HorizontalSpeed == 4.5f, "platform take-off transfers horizontal velocity");
        m.Reset();
        Check(m.HorizontalSpeed == 0f && m.VerticalSpeed == 0f, "reset clears motion");
    }

    private static void TestRaceLifecycle()
    {
        var r = new Race();
        r.Fall();
        Check(r.Phase == RacePhase.Ready, "fall before start ignored");
        r.Step(false);
        Check(r.ElapsedTicks == 0 && r.Phase == RacePhase.Ready, "ready does not tick");
        r.Step(true);
        Check(r.ElapsedTicks == 1 && r.Phase == RacePhase.Racing, "intent starts race");
        Check(!r.Finish(), "finish requires checkpoint");
        r.Fall();
        r.ReachCheckpoint();
        Check(!r.CheckpointReached && !r.Finish(), "checkpoint and finish ignored during recovery");
        for (int i = 0; i < Race.RecoveryTicks - 1; i++) r.Step(false);
        Check(r.Phase == RacePhase.Recovering && !r.ShouldRespawn, "recovery delay");
        r.Step(false);
        Check(r.ShouldRespawn && r.ElapsedTicks == 46, "recovery counts toward time");
        r.ReachCheckpoint();
        r.Fall();
        for (int i = 0; i < Race.RecoveryTicks; i++) r.Step(false);
        Check(r.CheckpointReached && r.ShouldRespawn, "checkpoint survives fall");
        Check(r.Finish(), "finish after checkpoint");
        int finishTicks = r.ElapsedTicks;
        r.Step(true);
        Check(r.ElapsedTicks == finishTicks, "finish freezes clock");
        r.Restart();
        Check(r.Phase == RacePhase.Ready && !r.CheckpointReached && r.ElapsedTicks == 0, "restart resets race");
        Check(Race.FormatTime(61) == "00:01.016", "timer truncates milliseconds");
    }

    private static void TestOscillation()
    {
        Check(Math.Abs(Oscillation.Sample(0f, 4f, 0f)) < 0.0001f, "oscillation starts at phase");
        Check(Math.Abs(Oscillation.Sample(1f, 4f, 0f) - 1f) < 0.0001f, "oscillation quarter cycle");
        bool rejected = false;
        try { Oscillation.Sample(0f, 0f, 0f); }
        catch (ArgumentOutOfRangeException) { rejected = true; }
        Check(rejected, "invalid period rejected");
    }

    private static void Check(bool condition, string name)
    {
        if (!condition) throw new Exception("Failed: " + name);
        checks++;
    }
}
