package xyz.canardoux.TauEngine;
/*
 * Copyright 2018, 2019, 2020, 2021 Canardoux.
 *
 * This file is part of Flutter-Sound.
 *
 * Flutter-Sound is free software: you can redistribute it and/or modify
 * it under the terms of the Mozilla Public License version 2 (MPL2.0),
 * as published by the Mozilla organization.
 *
 * Flutter-Sound is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * MPL General Public License for more details.
 *
 * This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/.
 */

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.NoiseSuppressor;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import java.io.FileOutputStream;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.nio.ShortBuffer;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;
import java.util.Arrays;
import java.lang.Math;
import xyz.canardoux.TauEngine.Flauto.*;
import xyz.canardoux.TauEngine.FlautoRecorderInterface;
import xyz.canardoux.TauEngine.FlautoRecorder;


public class FlautoRecorderEngine
	implements FlautoRecorderInterface
{
		private AudioRecord recorder = null;
		// Omi patch: AudioRecord is read by a Reader on its own thread, not on the main looper.
		private Thread recordingThread = null;
		private volatile Reader reader = null;
		private volatile boolean isRecording = false;
		private volatile double maxAmplitude = 0;
		private double previousAmplitude = 0;
		private volatile int nbrSamples;

	String filePath;
		int totalBytes = 0;
		t_CODEC codec;
		FlautoRecorder session = null;
		FileOutputStream outputStream = null;
		final private Handler mainHandler = new Handler (Looper.getMainLooper ());




	private short getShort(byte argB1, byte argB2) {
		return (short)(argB1 | (argB2 << 8));
	}

	private void writeAudioDataToFile(t_CODEC codec, int sampleRate, int numChannels, String aFilePath) throws IOException
	{
			// Write the output audio in byte
			System.out.println("---> writeAudioDataToFile");
			totalBytes = 0;
			outputStream = null;
			filePath = aFilePath;
			if (filePath != null)
			{
				outputStream = new FileOutputStream(filePath);

				if (codec == t_CODEC.pcm16WAV) {
					FlautoWaveHeader header = new FlautoWaveHeader
						(
							FlautoWaveHeader.FORMAT_PCM,
							(short) numChannels,
							sampleRate,
							(short) 16,
							100000 // total number of bytes // Will be orverwritten when stop()

						);
					header.write(outputStream);
				}
			}
			System.out.println("<--- writeAudioDataToFile");
	}

	// Omi patch: closes the stream the Reader owned, with the Reader's totals.
	void closeAudioDataFile(FileOutputStream outputStream, String filePath, t_CODEC codec, int totalBytes) throws Exception
	{

		if (outputStream != null) {
			outputStream.close();
			if (codec == t_CODEC.pcm16WAV) {
				RandomAccessFile fh = new RandomAccessFile(filePath, "rw");
				fh.seek(4);
				int x = totalBytes + 36;
				fh.write(x >> 0);
				fh.write(x >> 8);
				fh.write(x >> 16);
				fh.write(x >> 24);


				fh.seek(FlautoWaveHeader.HEADER_LENGTH - 4);
				fh.write(totalBytes >> 0);
				fh.write(totalBytes >> 8);
				fh.write(totalBytes >> 16);
				fh.write(totalBytes >> 24);
				fh.close();
			}
		}

	}

	int[] tabCodec =
		{
			AudioFormat.ENCODING_DEFAULT, // DEFAULT
			AudioFormat.ENCODING_AAC_LC, // aacADTS
			0, // opusOGG
			0, // opusCAF
			AudioFormat.ENCODING_MP3, // MP3 // Not used
			0, // vorbisOGG
			AudioFormat.ENCODING_PCM_16BIT, // pcm16
			AudioFormat.ENCODING_PCM_16BIT, // pcm16WAV
			0, // pcm16AIFF
			0, // pcm16CAF
			0, // flac
			0, // aacMP4
			0, // amrNB
			0, // amrWB

			/// Raw PCM Linear 8
			0,

			/// Raw PCM with 32 bits Floating Points
			AudioFormat.ENCODING_PCM_FLOAT,
			
			/// pcm with a WebM format
			0,
			
			/// Opus with a WebM format
			0,
			
			/// Vorbis with a WebM format
			0,
		
			/// Linear PCM32 PCM, which is a Wave file.
			AudioFormat.ENCODING_PCM_FLOAT,
		};


/*
	int writeData32Interleavedxxx(
			t_CODEC theCodec,
			Integer numChannels,
			Boolean interleaved,
			int bufferSize)
	{
		int n = 0;
		int r = 0;
		ByteBuffer byteBuffer = ByteBuffer.allocate(bufferSize);
		FloatBuffer floatBuffer = FloatBuffer.allocate(bufferSize/4);

		while (isRecording ) {
			//ShortBuffer shortBuffer = ShortBuffer.allocate(bufferSize/2);
			try {
				// gets the voice output from microphone to byte format
				if ( Build.VERSION.SDK_INT >= 23 )
				{
					n = recorder.read(floatBuffer.array(), 0, bufferSize/4, AudioRecord.READ_NON_BLOCKING);

					if (codec == t_CODEC.pcmFloat32 ) {
						if (interleaved) {
							byteBuffer.asFloatBuffer().put(floatBuffer);
						}
					} else {

						n = recorder.read(byteBuffer.array(), 0, bufferSize, AudioRecord.READ_NON_BLOCKING);
					}

				}
				else
				{
					throw new Exception("Android SDK must be >= 23");
				}
				final int elementCount = n;//2 * n;

				if (n > 0) {
					totalBytes += n;
					r += n;
					if (outputStream != null) {
						outputStream.write(byteBuffer.array(), 0, elementCount);
					} else {
						if (codec == t_CODEC.pcmFloat32 )
						{
							if (!interleaved) {
								ArrayList<float[]> data = new ArrayList();
								for (int channel = 0; channel < numChannels; ++channel)
								{
									FloatBuffer buffer = FloatBuffer.allocate(n/numChannels);
									for (int i = 0; i < n/numChannels; ++i)
									{
										buffer.put( floatBuffer.get(numChannels * i + channel));
									}
									data.add(buffer.array());
								}
							}
							ByteBuffer buf = ByteBuffer.allocate(bufferSize);
							floatBuffer.rewind();
							buf.rewind();
							buf.asFloatBuffer().put(floatBuffer);
							mainHandler.post(new Runnable() {
								@Override
								public void run() {
									session.recordingData(Arrays.copyOfRange(buf.array(), 0, elementCount));
								}
							});
						} else
						{
							mainHandler.post(new Runnable() {
								@Override
								public void run() {
									session.recordingData(Arrays.copyOfRange(byteBuffer.array(), 0, elementCount));
								}
							});

						}

					}

					if (codec == t_CODEC.pcmFloat32 && interleaved)
					{
						float m = 0;
						for (int i = 0; i < n / 4; ++i)
						{
							float curSample = floatBuffer.get(i);
							if (curSample > m)
							{
								m = curSample;
							}
						}
						m *= 0x7FFF;
						if ( m > maxAmplitude )
						{
							maxAmplitude = m;
						}

						++ nbrSamples;

					} else
					if (codec == t_CODEC.pcm16 || codec == t_CODEC.pcm16WAV)
					{
						for (int i = 0; i < n / 2; ++i)
						{
							short curSample = getShort(byteBuffer.array()[i * 2], byteBuffer.array()[i * 2 + 1]);
							if (curSample > maxAmplitude)
							{
								maxAmplitude = curSample;
							}
						}
						++ nbrSamples;

					}


				} else
				{
					break;
				}
				if ( Build.VERSION.SDK_INT < 23 ) // We must break the loop, because n is always 1024 (READ_BLOCKING_MODE)
					break;
			} catch (Exception e) {
				System.out.println(e);
				break;
			}
		}
		if (isRecording)
			mainHandler.post(p);

		return r;

	}
*/

	// Omi patch: only the samples the last read returned count.
	void computeMaxAmplitude16(byte[] array, int n)
	{
		for (int i = 0; i < n / 2; ++i)
		{
			short curSample = getShort(array[i * 2], array[i * 2 + 1]);
			int m = Math.abs(curSample);
			if (m > maxAmplitude)
			{
				maxAmplitude = m;
			}
		}
		++ nbrSamples;
	}

	void computeMaxAmplitude32(float[] b)
	{
		int ln = b.length;
		float m = 0;
		for (int i = 0; i < ln / 2; ++i)
		{
			float sample = Math.abs(b[i]);
			if (sample > m)
				m = sample;
		}
		m *= 0x7FFF;
		if ( m > maxAmplitude )
		{
			maxAmplitude = m;
		}

		++ nbrSamples;
	}

	ArrayList<byte[]> uninterleaved16(Integer numChannels, byte[] b)
	{
		ArrayList<byte[]> r = new ArrayList();
		int ln = b.length;
		for (int channel = 0; channel < numChannels; ++channel)
		{
			int xln = ln/numChannels;
			byte[] x = new byte[xln];
			for (int i = 0; i < xln/2; ++i)
			{
				int pos = 2 * (channel + i * numChannels );
				if (pos >= ln)
				{
					pos = pos;
				}
				x[2*i] = b[pos]; // Little endian
				x[2*i+1]= b[pos+1];
			}
			r.add(x);
		}
		return r;
	}


	// Omi patch: upstream polled AudioRecord on the main looper and re-posted that loop once
	// per buffer, so main never went idle and Android reported ANRs. One Reader per start now
	// reads with blocking reads on its own thread and posts only the audio to main. It owns
	// the AudioRecord and output file and releases both when it exits, so stop never tears
	// them down under a live read. Deliveries check `running`, so nothing reaches the plugin
	// after stop.
	final class Reader implements Runnable
	{
		final AudioRecord rec;
		final FileOutputStream out;
		final String path;
		final t_CODEC codec;
		final int numChannels;
		final boolean interleaved;
		final int readLn;
		final FlautoRecorder target;
		final byte[] bytes;
		final float[] floats;
		volatile boolean running = true;
		int total = 0;

		Reader(AudioRecord rec, FileOutputStream out, String path, t_CODEC codec, int numChannels,
			   boolean interleaved, int readLn, FlautoRecorder target)
		{
			this.rec = rec;
			this.out = out;
			this.path = path;
			this.codec = codec;
			this.numChannels = numChannels;
			this.interleaved = interleaved;
			this.readLn = readLn;
			this.target = target;
			boolean pcm16 = codec == t_CODEC.pcm16 || codec == t_CODEC.pcm16WAV;
			bytes = pcm16 ? new byte[readLn] : null;
			floats = pcm16 ? null : new float[readLn / 4];
		}

		@Override
		public void run()
		{
			android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
			try {
				while (running) {
					int n = bytes != null ? read16() : (interleaved ? read32Interleaved() : read32());
					if (n < 0) {
						// e.g. ERROR_DEAD_OBJECT: no reader is left, so the engine is not recording.
						if (reader == this)
							isRecording = false;
						break;
					}
					if (n == 0)
						Thread.sleep(10); // paused: read returns 0 at once
				}
			} catch (InterruptedException e) {
				// stop interrupts a paused reader
			} catch (Exception e) {
				System.out.println(e);
			} finally {
				running = false;
				try {
					rec.release();
				} catch (Exception e) {
				}
				try {
					closeAudioDataFile(out, path, codec, total);
				} catch (Exception e) {
					System.out.println(e);
				}
			}
		}

		void post(final Runnable delivery)
		{
			if (!running)
				return;
			mainHandler.post(new Runnable() {
				@Override
				public void run() {
					if (running)
						delivery.run();
				}
			});
		}

		int read16()
		{
			int n = rec.read(bytes, 0, readLn, AudioRecord.READ_BLOCKING);
			if (n <= 0 || !running)
				return n;
			total += n;
			if (out != null) {
				try {
					out.write(bytes, 0, n);
				} catch (Exception e) {
					System.out.println(e);
				}
			} else {
				final byte[] b = Arrays.copyOfRange(bytes, 0, n);
				if (interleaved) {
					post(() -> target.recordingData(b));
				} else {
					final ArrayList<byte[]> x = uninterleaved16(numChannels, b);
					post(() -> target.recordingDataInt16(x));
				}
			}
			computeMaxAmplitude16(bytes, n);
			return n;
		}

		int read32()
		{
			int n = rec.read(floats, 0, floats.length, AudioRecord.READ_BLOCKING);
			if (n <= 0 || !running)
				return n;
			total += n;
			final ArrayList<float[]> r = new ArrayList<float[]>();
			int frameSize = n / numChannels;
			for (int channel = 0; channel < numChannels; ++channel) {
				float[] fb = new float[frameSize];
				for (int i = 0; i < frameSize; ++i)
					fb[i] = floats[channel + i * numChannels];
				r.add(fb);
			}
			post(() -> target.recordingDataFloat32(r));
			computeMaxAmplitude32(Arrays.copyOf(floats, n));
			return n;
		}

		int read32Interleaved()
		{
			int n = rec.read(floats, 0, floats.length, AudioRecord.READ_BLOCKING);
			if (n <= 0 || !running)
				return n;
			total += n * 4;
			ByteBuffer buf = ByteBuffer.allocate(n * 4).order(ByteOrder.nativeOrder());
			buf.asFloatBuffer().put(floats, 0, n);
			final byte[] b = buf.array();
			post(() -> target.recordingData(b));
			computeMaxAmplitude32(Arrays.copyOf(floats, n));
			return n * 4;
		}
	}

		public void _startRecorder
		(
			Integer numChannels,

			Boolean interleaved,
			Integer sampleRate,
			Integer bitRate,
			Integer bufferSize,
			t_CODEC theCodec,
			String path,
			int audioSource,
			boolean							noiseSuppression	,
			boolean							echoCancellation	,

			FlautoRecorder theSession

		) throws Exception
	{
		if ( Build.VERSION.SDK_INT < 21)
			throw new Exception ("Need at least SDK 21");
		session = theSession;
		codec = theCodec;
		int channelConfig = (numChannels == 1) ? AudioFormat.CHANNEL_IN_MONO : AudioFormat.CHANNEL_IN_STEREO;
		int audioFormat = tabCodec[codec.ordinal()];
		int minBufferSize = AudioRecord.getMinBufferSize
			(
				sampleRate,
			      	channelConfig,
				tabCodec[codec.ordinal()]
			) * 2;

			int bufLn = Math.max(minBufferSize, bufferSize);

		recorder = new AudioRecord( 	audioSource,
										sampleRate,
										channelConfig,
		                            	audioFormat,
		                            	bufLn
					);

		if (recorder.getState() == AudioRecord.STATE_INITIALIZED)
		{
			if (noiseSuppression) {
				NoiseSuppressor.create (recorder.getAudioSessionId ());
			}
			if (echoCancellation) {
				AcousticEchoCanceler.create (recorder.getAudioSessionId ());
			}
			recorder.startRecording();
			isRecording = true;
			try {
				writeAudioDataToFile(codec, sampleRate, numChannels, path);
			} catch (Exception e) {
				e.printStackTrace();
			}
			// Omi patch: read at most 100 ms per call so chunks keep a live cadence.
			int bytesPerFrame = numChannels * (audioFormat == AudioFormat.ENCODING_PCM_FLOAT ? 4 : 2);
			int readLn = Math.min(bufLn, Math.max(1, sampleRate / 10) * bytesPerFrame);
			reader = new Reader(recorder, outputStream, filePath, codec, numChannels, interleaved, readLn, session);
			recordingThread = new Thread(reader, "FlautoRecorderEngine");
			recordingThread.start();
		} else
		{
			recorder.release();
			recorder = null;
			throw new Exception("Cannot initialize the AudioRecord");
		}

	}

	public void _stopRecorder (  ) throws Exception
	{
		// Omi patch: stop the Reader and wait for it. It releases the AudioRecord and closes
		// the file itself when it exits, also when that happens after this wait gives up.
		Reader r = reader;
		Thread t = recordingThread;
		reader = null;
		recordingThread = null;
		recorder = null;
		outputStream = null;
		isRecording = false;
		if (r == null)
			return;
		r.running = false;
		try
		{
			r.rec.stop(); // ends a blocking read
		} catch ( Exception e )
		{
		}
		t.interrupt(); // ends a paused reader's sleep
		try
		{
			t.join(1000);
		} catch ( InterruptedException e )
		{
			Thread.currentThread().interrupt();
		}
		if (t.isAlive())
			System.out.println("FlautoRecorderEngine: reader still running after stop; it releases the recorder when it exits");
		mainHandler.removeCallbacksAndMessages(null); // this engine's queued deliveries
	}

	public boolean pauseRecorder( )
	{
		try
		{
			recorder.stop();
			return true;
		} catch(Exception e)
		{
			e.printStackTrace();
			return false;
		}
	}

	public boolean resumeRecorder(  )
	{
		try
		{
			recorder.startRecording();
			return true;
		} catch(Exception e)
		{
			e.printStackTrace();
			return false;
		}
	}

	public double getMaxAmplitude ()
	{
		if (nbrSamples > 0) {
			previousAmplitude = maxAmplitude;
			maxAmplitude = 0;
			nbrSamples = 0;
		}
		return previousAmplitude;
	}
}
