param(
    [Parameter(Mandatory = $true)]
    [string]$InputMp4,

    [Parameter(Mandatory = $true)]
    [string]$OutputDirectory,

    [int]$ThumbnailWidth = 480,

    [int]$ExpectedWidth = 1440,

    [int]$ExpectedHeight = 1080
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$source = @'
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;

public static class MfRgbDecoder
{
    private const uint FirstVideoStream = 0xFFFFFFFC;
    private const uint EndOfStreamFlag = 0x00000002;
    private static Guid EnableVideoProcessing = new Guid("fb394f3d-ccf1-42ee-bbb3-f9b845d5681d");
    private static Guid MajorType = new Guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f");
    private static Guid VideoType = new Guid("73646976-0000-0010-8000-00aa00389b71");
    private static Guid SubType = new Guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5");
    private static Guid Rgb32Type = new Guid("00000016-0000-0010-8000-00aa00389b71");

    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFStartup(int version, int flags);
    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFShutdown();
    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFCreateAttributes(out IntPtr attributes, uint initialSize);
    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFCreateMediaType(out IntPtr mediaType);
    [DllImport("mfreadwrite.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int MFCreateSourceReaderFromURL(string url, IntPtr attributes, out IntPtr reader);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SetCurrentMediaTypeFn(IntPtr self, uint stream, IntPtr reserved, IntPtr mediaType);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadSampleFn(IntPtr self, uint stream, uint controlFlags,
        out uint actualStream, out uint flags, out long timestamp, out IntPtr sample);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SetGuidFn(IntPtr self, ref Guid key, ref Guid value);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SetUInt32Fn(IntPtr self, ref Guid key, uint value);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ConvertToContiguousBufferFn(IntPtr self, out IntPtr buffer);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int LockBufferFn(IntPtr self, out IntPtr data, out uint maximumLength, out uint currentLength);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int UnlockBufferFn(IntPtr self);

    private static IntPtr VTableEntry(IntPtr instance, int index)
    {
        return Marshal.ReadIntPtr(Marshal.ReadIntPtr(instance), index * IntPtr.Size);
    }

    private static int SetGuid(IntPtr instance, int index, ref Guid key, ref Guid value)
    {
        return Marshal.GetDelegateForFunctionPointer<SetGuidFn>(VTableEntry(instance, index))
            (instance, ref key, ref value);
    }

    private static void Check(int hr, string operation)
    {
        if (hr < 0)
            Marshal.ThrowExceptionForHR(hr, new IntPtr(-1));
    }

    public static int Decode(string input, string outputDirectory, int width, int height, int thumbnailWidth)
    {
        Directory.CreateDirectory(outputDirectory);
        Check(MFStartup(0x00020070, 0), "MFStartup");
        IntPtr attributes = IntPtr.Zero;
        IntPtr reader = IntPtr.Zero;
        IntPtr outputType = IntPtr.Zero;
        int frameCount = 0;
        try
        {
            Check(MFCreateAttributes(out attributes, 1), "MFCreateAttributes");
            Check(Marshal.GetDelegateForFunctionPointer<SetUInt32Fn>(VTableEntry(attributes, 21))
                (attributes, ref EnableVideoProcessing, 1), "enable video processing");
            Check(MFCreateSourceReaderFromURL(Path.GetFullPath(input), attributes, out reader), "open media source");
            Check(MFCreateMediaType(out outputType), "MFCreateMediaType");
            Check(SetGuid(outputType, 24, ref MajorType, ref VideoType), "set output major type");
            Check(SetGuid(outputType, 24, ref SubType, ref Rgb32Type), "set RGB32 output subtype");
            Check(Marshal.GetDelegateForFunctionPointer<SetCurrentMediaTypeFn>(VTableEntry(reader, 7))
                (reader, FirstVideoStream, IntPtr.Zero, outputType), "set RGB32 output media type");

            var jpegEncoder = Array.Find(ImageCodecInfo.GetImageEncoders(), c => c.MimeType == "image/jpeg");
            if (jpegEncoder == null)
                throw new InvalidOperationException("Windows JPEG encoder is unavailable.");
            var quality = new EncoderParameters(1);
            quality.Param[0] = new EncoderParameter(Encoder.Quality, 82L);

            while (true)
            {
                uint actualStream;
                uint flags;
                long timestamp;
                IntPtr sample;
                int hr = Marshal.GetDelegateForFunctionPointer<ReadSampleFn>(VTableEntry(reader, 9))
                    (reader, FirstVideoStream, 0, out actualStream, out flags, out timestamp, out sample);
                Check(hr, "ReadSample");
                try
                {
                    if (sample != IntPtr.Zero)
                    {
                        IntPtr buffer = IntPtr.Zero;
                        try
                        {
                            Check(Marshal.GetDelegateForFunctionPointer<ConvertToContiguousBufferFn>(VTableEntry(sample, 41))
                                (sample, out buffer), "ConvertToContiguousBuffer");
                            IntPtr data;
                            uint maxLength;
                            uint currentLength;
                            Check(Marshal.GetDelegateForFunctionPointer<LockBufferFn>(VTableEntry(buffer, 3))
                                (buffer, out data, out maxLength, out currentLength), "IMFMediaBuffer.Lock");
                            try
                            {
                                int rowBytes = checked(width * 4);
                                long required = (long)rowBytes * height;
                                if (currentLength < required)
                                    throw new InvalidDataException("Decoded RGB buffer is shorter than the declared frame size.");
                                byte[] pixels = new byte[(int)required];
                                Marshal.Copy(data, pixels, 0, pixels.Length);

                                using (var image = new Bitmap(width, height, PixelFormat.Format32bppRgb))
                                {
                                    var rect = new Rectangle(0, 0, width, height);
                                    var bits = image.LockBits(rect, ImageLockMode.WriteOnly, PixelFormat.Format32bppRgb);
                                    try
                                    {
                                        if (bits.Stride != rowBytes)
                                            throw new InvalidDataException("Unexpected GDI+ bitmap row stride.");
                                        Marshal.Copy(pixels, 0, bits.Scan0, pixels.Length);
                                    }
                                    finally
                                    {
                                        image.UnlockBits(bits);
                                    }

                                    int thumbnailHeight = (int)Math.Round((double)thumbnailWidth * height / width);
                                    using (var thumbnail = new Bitmap(thumbnailWidth, thumbnailHeight, PixelFormat.Format24bppRgb))
                                    using (var graphics = Graphics.FromImage(thumbnail))
                                    {
                                        graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                                        graphics.PixelOffsetMode = PixelOffsetMode.HighQuality;
                                        graphics.DrawImage(image, new Rectangle(0, 0, thumbnailWidth, thumbnailHeight));
                                        string filename = Path.Combine(outputDirectory, frameCount.ToString("D6") + ".jpg");
                                        thumbnail.Save(filename, jpegEncoder, quality);
                                    }
                                }
                                frameCount++;
                            }
                            finally
                            {
                                Marshal.GetDelegateForFunctionPointer<UnlockBufferFn>(VTableEntry(buffer, 4))(buffer);
                            }
                        }
                        finally
                        {
                            if (buffer != IntPtr.Zero) Marshal.Release(buffer);
                        }
                    }
                }
                finally
                {
                    if (sample != IntPtr.Zero) Marshal.Release(sample);
                }

                if ((flags & EndOfStreamFlag) != 0)
                    break;
            }
            quality.Dispose();
            return frameCount;
        }
        finally
        {
            if (outputType != IntPtr.Zero) Marshal.Release(outputType);
            if (reader != IntPtr.Zero) Marshal.Release(reader);
            if (attributes != IntPtr.Zero) Marshal.Release(attributes);
            MFShutdown();
        }
    }
}
'@

Add-Type -TypeDefinition $source -ReferencedAssemblies 'System.Drawing.dll'
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$count = [MfRgbDecoder]::Decode((Resolve-Path -LiteralPath $InputMp4).Path, (Resolve-Path -LiteralPath $OutputDirectory).Path, $ExpectedWidth, $ExpectedHeight, $ThumbnailWidth)
Write-Output "decoded_frames=$count thumbnail_size=${ThumbnailWidth}x$([int]([math]::Round($ThumbnailWidth * $ExpectedHeight / $ExpectedWidth)))"
